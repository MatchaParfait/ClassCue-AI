"""Install the pinned Windows PyTorch wheels into isolated runtime environments.
为各独立运行环境安装固定的 Windows PyTorch 包，并共享同卷文件。
"""

from contextlib import contextmanager
from collections import Counter
import base64
import csv
from functools import cache
import hashlib
import errno
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
from threading import RLock
from time import monotonic
from urllib.parse import quote
from urllib.request import Request, urlopen
from zipfile import ZipFile

from filelock import FileLock


VERSION = "2.10.0"
STORE = "torch-packages"
LOCK = "torch-packages-setup.lock"
_STATS_MARKER = "torch-packages.changed"
_STATS_LOCK = RLock()
_STATS = {}
WHEEL_HASHES = {
    ("torch", "cu128"): "fbde8f6a9ec8c76979a0d14df21c10b9e5cab6f0d106a73ca73e2179bc597cae",
    ("torchaudio", "cu128"): "9a890dfbc7a3301f5ce7930f3ce452841f0c34e51686609628e99ed52c5cc775",
    ("torch", "cpu"): "21cb5436978ef47c823b7a813ff0f8c2892e266cfe0f1d944879b5fba81bf4e1",
    ("torchaudio", "cpu"): "32707736ef079a673433ca36c227c135375602b74d41ee21ff18d1e75caee0b0",
}
# RECORD digests from the four wheels verified against WHEEL_HASHES.
RECORD_HASHES = {
    ("torch", "cu128"): "1ddd98a5fe7ffc1e92562ac6cc521684e19f4ff287c4f27db8b62ef9a1bd42d7",
    ("torch", "cpu"): "612ce085601bc6d730e19b16d0c20fb9e257e0f7fd76b78d1c2c0dfcaeeb4c0a",
    ("torchaudio", "cu128"): "e38753773bbb1176bd29644cdc5a39051e4aedc07cebc09f1ca32c7cfdcc1f97",
    ("torchaudio", "cpu"): "e8af14c5d44ed433cb6b86f373770d9eb6e88d49265b46de45a569174fa8056e",
}
_PACKAGE_ROOTS = {
    "torch": {"torch", "torchgen", "functorch"},
    "torchaudio": {"torchaudio", "torio"},
}
ASR_ENVIRONMENTS = {
    "firered": ("firered-asr2",),
    "qwen": ("qwen-asr",),
    "paraformer": ("paraformer-cpu", "paraformer-gpu"),
    "dolphin": ("dolphin-cpu", "dolphin-gpu"),
}


def wheel_name(package, variant):
    return f"{package}-{VERSION}+{variant}-cp312-cp312-win_amd64.whl"


def install_command(pip, directory, *, gpu, audio=False):
    return [sys.executable, "-m", "classcue.storage.torch_packages", str(directory),
            "cu128" if gpu else "cpu", "audio" if audio else "torch", *pip]


def runtime_targets(directory, label):
    return [(directory, label), (directory.with_name(directory.name + ".previous"), label),
            (directory.with_name(directory.name + ".incomplete"), label)]


def locally_available(root, package, variant):
    image = root / STORE / f"{package}-{VERSION}+{variant}" / "verified.json"
    return image.is_file() or (root / "wheels" / wheel_name(package, variant)).is_file()


def installed_image_available(root, package, variant):
    marker = root / STORE / f"{package}-{VERSION}+{variant}" / "verified.json"
    try:
        return json.loads(marker.read_text(encoding="utf-8")).get("wheel") == WHEEL_HASHES[package, variant]
    except (OSError, ValueError, AttributeError):
        return False


def _safe(path):
    if path.resolve() != path.absolute() or (
        path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400
    ):
        raise ValueError("PyTorch 目录不能经过链接或目录联接")
    return path


def _verified(path, expected):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == expected


def _wheel(root, package, variant, expected):
    name = wheel_name(package, variant)
    cached = _safe(root / "wheels" / name)
    if _verified(cached, expected):
        return cached, False
    download = _safe(root / STORE / (name + ".part"))
    from classcue.desktop.transient_receipts import track
    with track(root.parent, [download]):
        return _download_wheel(download, package, variant, name, expected)


def _download_wheel(download, package, variant, name, expected):
    download.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {package}", flush=True)
    if _verified(download, expected):
        return download, True
    for host in ("download.pytorch.org", "download-r2.pytorch.org"):
        url = f"https://{host}/whl/{variant}/{quote(name)}"
        offset = download.stat().st_size if download.is_file() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            with urlopen(Request(url, headers=headers), timeout=120) as source:
                append = source.status == 206 and source.headers.get("Content-Range", "").startswith(f"bytes {offset}-")
                if source.status == 206 and not append:
                    raise OSError("PyTorch 下载返回了不匹配的续传区间")
                with download.open("ab" if append else "wb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
        except OSError:
            continue
        if _verified(download, expected):
            return download, True
        download.unlink()
    raise ValueError(f"{package} 安装包下载失败或 SHA-256 校验失败")


def _package_files(image, package, variant, expected):
    manifest = _safe(image / "verified.json")
    if not manifest.is_file():
        return None
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if record["wheel"] != expected or not isinstance(record["files"], dict):
        raise ValueError("共享 PyTorch 包清单无效")
    record_name = f"{package}-{VERSION}+{variant}.dist-info/RECORD"
    record_path = _safe(image / record_name)
    if not _verified(record_path, RECORD_HASHES[package, variant]):
        raise ValueError("共享 PyTorch 包的 RECORD 校验失败")
    files = {}
    with record_path.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))
    if {row[0] for row in rows} != record["files"].keys():
        raise ValueError("共享 PyTorch 包文件清单不完整")
    for name, digest, size in rows:
        relative = _member(name, package, variant)
        path = _safe(image / relative)
        if name != record_name:
            encoded = digest.removeprefix("sha256=")
            expected_hash = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).hex()
            if (not digest.startswith("sha256=") or not path.is_file()
                    or path.stat().st_size != int(size) or not _verified(path, expected_hash)):
                raise ValueError(f"共享 PyTorch 包文件缺失或已更改：{relative.name}")
        files[relative] = path
    if not files:
        raise ValueError("共享 PyTorch 包清单为空")
    return files


def _member(name, package, variant):
    path = PurePosixPath(name)
    allowed = _PACKAGE_ROOTS[package] | {f"{package}-{VERSION}+{variant}.dist-info"}
    if (len(path.parts) < 2 or path.parts[0] not in allowed
            or ".." in path.parts or "\\" in name or ":" in name):
        raise ValueError(f"无效的 PyTorch 安装包路径：{name}")
    return Path(*path.parts)


def _image(root, package, variant):
    from .cleanup_progress import cleanup_directories, cleanup_events

    expected = WHEEL_HASHES[package, variant]
    pool = _safe(root / STORE)
    image = _safe(pool / f"{package}-{VERSION}+{variant}")
    try:
        if (files := _package_files(image, package, variant, expected)) is not None:
            return files
    except (KeyError, ValueError, OSError):
        # A replacement image must get fresh file identities. Existing
        # environments may still reference the previous image.
        pass
    staging = _safe(image.with_name(image.name + ".preparing"))
    with cleanup_events(None):
        if staging.exists():
            cleanup_directories(pool, [(staging, "未完成的 PyTorch 包")], scope="准备 PyTorch 包")
    staging.mkdir(parents=True)
    archive, temporary = _wheel(root, package, variant, expected)
    sizes = {}
    with ZipFile(archive) as wheel:
        for entry in wheel.infolist():
            if entry.is_dir():
                continue
            target = staging / _member(entry.filename, package, variant)
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("PyTorch 安装包包含链接")
            target.parent.mkdir(parents=True, exist_ok=True)
            with wheel.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            sizes[entry.filename] = entry.file_size
    (staging / "verified.json").write_text(
        json.dumps({"wheel": expected, "files": sizes}), encoding="utf-8",
    )
    files = _package_files(staging, package, variant, expected)
    with cleanup_events(None):
        if image.exists():
            cleanup_directories(pool, [(image, "无效的 PyTorch 包")], scope="准备 PyTorch 包")
    staging.rename(image)
    if temporary:
        archive.unlink()
    return {relative: image / relative for relative in files}


def _attach(files, site):
    shared = False
    for relative, source in files.items():
        target = _safe(site / relative)
        if target.exists() and target.samefile(source):
            shared = True
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = _safe(target.with_name(target.name + ".classcue-link"))
        temporary.unlink(missing_ok=True)
        try:
            if relative.parts[0].endswith(".dist-info"):
                shutil.copyfile(source, temporary)
            else:
                try:
                    temporary.hardlink_to(source)
                    shared = True
                except OSError as error:
                    if (getattr(error, "winerror", None) not in {1, 17, 50, 1142}
                            and error.errno not in {errno.EXDEV, errno.ENOTSUP}):
                        raise
                    shutil.copyfile(source, temporary)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return shared


def install(directory, variant, audio, pip):
    directory = _safe(Path(directory).absolute())
    root = _safe(directory.parent)
    site = _safe(directory / "Lib" / "site-packages")
    python = directory / "Scripts" / "python.exe"
    target_check = ("import platform, sys; "
                    "sys.exit(not (sys.version_info[:2] == (3, 12) and sys.platform == 'win32' "
                    "and platform.machine().upper() in ('AMD64', 'X86_64') and sys.maxsize > 2**32))")
    if not site.is_dir() or subprocess.run([str(python), "-I", "-S", "-c", target_check]).returncode:
        raise RuntimeError("共享 PyTorch 需要 64 位 Windows Python 3.12")
    packages = ("torch", "torchaudio") if audio else ("torch",)
    with FileLock(str(_safe(root / LOCK)), timeout=30):
        try:
            for package in packages:
                files = _image(root, package, variant)
                if not _attach(files, site):
                    from .cleanup_progress import cleanup_directories

                    image = root / STORE / f"{package}-{VERSION}+{variant}"
                    if all(path.stat().st_nlink == 1 for path in files.values()):
                        cleanup_directories(root / STORE, [(image, "PyTorch 安装副本")], scope="准备 PyTorch 包")
        finally:
            invalidate_storage_stats(root)
    # Resolve wheel dependencies with the normal installer. Exact local
    # versions prevent it from replacing the files just attached.
    subprocess.run([*pip, *(f"{name}=={VERSION}+{variant}" for name in packages),
                    "--index-url", f"https://download.pytorch.org/whl/{variant}"], check=True)


@cache
def _file_standard_query():
    import ctypes
    from ctypes import wintypes

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [("allocated", ctypes.c_longlong), ("size", ctypes.c_longlong),
                    ("links", wintypes.DWORD), ("pending", ctypes.c_ubyte),
                    ("directory", ctypes.c_ubyte)]

    query = ctypes.windll.kernel32.GetFileInformationByHandleEx
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    query.restype = wintypes.BOOL
    return query, FileStandardInfo


def allocation(path, info):
    if os.name != "nt":
        return getattr(info, "st_blocks", 0) * 512
    import ctypes
    import msvcrt

    query, standard_info = _file_standard_query()
    result = standard_info()
    with path.open("rb") as file:
        if not query(msvcrt.get_osfhandle(file.fileno()), 1, ctypes.byref(result), ctypes.sizeof(result)):
            raise ctypes.WinError()
    return result.allocated


def _inventory(paths):
    counts, files = Counter(), {}
    for path in set(paths):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            continue
        key = info.st_dev, info.st_ino
        counts[key] += 1
        files[key] = path, info
    return counts, files


def files_under(directories):
    for directory in directories:
        if directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction()):
            continue
        if directory.is_dir():
            for parent, children, files in os.walk(directory):
                children[:] = [name for name in children if _safe_directory(Path(parent) / name)]
                yield from (Path(parent) / name for name in files)
        elif directory.is_file():
            yield directory


def _safe_directory(path):
    return not path.is_symlink() and not (hasattr(path, "is_junction") and path.is_junction())


def unused_images(root, paths, *, include_orphans=False):
    """Return package images whose consumers all belong to this cleanup."""
    pool = _safe(root / STORE)
    if not pool.is_dir():
        return []
    candidates, _ = _inventory(paths)
    images = []
    for package, variant in WHEEL_HASHES:
        image = _safe(pool / f"{package}-{VERSION}+{variant}")
        if not image.is_dir():
            continue
        links, files = _inventory(files_under([image]))
        selected_consumer = bool(links.keys() & candidates.keys())
        if (selected_consumer or include_orphans) and all(
            info.st_nlink <= links[key] + candidates[key] for key, (_, info) in files.items()
        ):
            images.append(image)
    return images


def allocated_for_unlink(paths):
    counts, files = _inventory(paths)
    return sum(allocation(path, info) for key, (path, info) in files.items()
               if info.st_nlink <= counts[key])


def storage_stats(root, directories, *, include_pool=True):
    paths = set(files_under(directories))
    counts, files = _inventory(paths)
    exclusive = shared = 0
    sizes = {}
    for key, (path, info) in files.items():
        try:
            sizes[key] = allocation(path, info)
        except OSError:
            continue
        if info.st_nlink <= counts[key]:
            exclusive += sizes[key]
        else:
            shared += sizes[key]
    release = exclusive
    if include_pool and paths and (root / STORE).is_dir():
        images = unused_images(root, paths)
        anchors, image_files = _inventory(files_under(images))
        for key, (path, info) in image_files.items():
            if info.st_nlink <= counts[key] + anchors[key]:
                try:
                    release += sizes[key] if key in sizes else allocation(path, info)
                except OSError:
                    continue
    return {"exclusive_bytes": exclusive, "shared_bytes": shared, "reclaimable_bytes": release}


def invalidate_storage_stats(root):
    with _STATS_LOCK:
        _STATS.clear()
    try:
        # The timestamp also lets a different app process detect mutations.
        _safe(root / _STATS_MARKER).touch(exist_ok=True)
    except OSError:
        pass


def cached_storage_stats(root, directories, *, refresh=False):
    key = root, tuple(directories)
    with _STATS_LOCK:
        try:
            generation = (root / _STATS_MARKER).stat().st_mtime_ns
        except FileNotFoundError:
            generation = None
        cached = _STATS.get(key)
        if not refresh and cached and cached[0] == generation and monotonic() - cached[1] < 30:
            return dict(cached[2])
        result = storage_stats(root, key[1])
        _STATS[key] = generation, monotonic(), result
        return dict(result)


def _restore_backup(directory, previous, failed):
    if not previous.exists() or (directory / "ready.json").is_file():
        return
    if directory.exists():
        # A failed candidate is kept for inspection and may be in use until
        # its worker exits. Do not recursively delete during recovery.
        directory.rename(failed)
    previous.rename(directory)


def recover_runtime(directory, lock_name):
    """Recover an interrupted prepare if its setup lock is free."""
    from filelock import Timeout

    previous = directory.with_name(directory.name + ".previous")
    if not previous.exists() or (directory / "ready.json").exists():
        return
    failed = directory.with_name(directory.name + ".incomplete")
    try:
        with FileLock(str(_safe(directory.parent / lock_name)), timeout=0):
            _restore_backup(_safe(directory), _safe(previous), _safe(failed))
            invalidate_storage_stats(directory.parent)
    except (OSError, ValueError, Timeout):
        # A current prepare owns the lock or a worker still holds a file.
        # The next explicit prepare can retry the recovery.
        return


@contextmanager
def preserve_runtime(directory):
    """Keep the previous environment recoverable until a new one is ready."""
    from .cleanup_progress import cleanup_directories

    directory = _safe(Path(directory).absolute())
    previous = _safe(directory.with_name(directory.name + ".previous"))
    failed = _safe(directory.with_name(directory.name + ".incomplete"))
    ready = directory / "ready.json"
    if failed.exists():
        cleanup_directories(directory.parent, [(failed, "未完成的运行环境")], scope="更新运行环境",
                            shared_runtime=True)
    _restore_backup(directory, previous, failed)
    if failed.exists():
        cleanup_directories(directory.parent, [(failed, "未完成的运行环境")], scope="更新运行环境",
                            shared_runtime=True)
    if previous.exists():
        cleanup_directories(directory.parent, [(previous, "旧运行环境")], scope="更新运行环境",
                            shared_runtime=True)
    if ready.is_file():
        directory.rename(previous)
    elif (directory / "pyvenv.cfg").exists() or (directory / "Lib" / "site-packages").is_dir():
        cleanup_directories(directory.parent, [(directory, "未完成的运行环境")], scope="更新运行环境",
                            shared_runtime=True)
    try:
        yield
    except BaseException:
        # Invalidate the candidate before moving it. If Windows refuses the
        # rename, the next prepare can still identify and restore the backup.
        ready.unlink(missing_ok=True)
        if directory.exists() and not failed.exists():
            directory.rename(failed)
        if previous.exists() and not directory.exists():
            previous.rename(directory)
        raise
    if previous.exists():
        cleanup_directories(directory.parent, [(previous, "旧运行环境")], scope="更新运行环境",
                            shared_runtime=True)
    invalidate_storage_stats(directory.parent)


if __name__ == "__main__":
    target, build, mode, *installer = sys.argv[1:]
    install(target, build, mode == "audio", installer)
