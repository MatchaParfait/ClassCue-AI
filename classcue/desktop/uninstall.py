"""Native-only Windows uninstall. The renderer never supplies a path or command."""
from __future__ import annotations

from contextlib import closing
import ctypes
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time

from classcue.storage import directories as locations
from classcue.storage.application_data_migration import CONFIG_FILES
from classcue.updates.security import MARKER, config, digest

PENDING = ".classcue-uninstall-pending"
SETUP_RECORD = ".classcue-inno-registration"
REPOSITORY = "MatchaParfait/ClassCue-AI"
OFFICIAL_KEY = "rtT1NS05rBMqW4f8kOVDozJhQQsgBoAjtPMDYSNHTgw="
REGKEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ClassCue-AI_is1"
HEXDIGEST = re.compile(r"[0-9a-f]{64}")
# Only private components under THIS release. Never walk data/, models/, .runtime/
# or the install root as a whole. Obsolete shared semantic-search assets stay put.
ASR_ENV = ("qwen-asr", "firered-asr2", "paraformer-cpu", "paraformer-gpu", "dolphin-cpu",
           "dolphin-gpu", "fun-asr-nano-cpu", "fun-asr-nano-gpu", "slides-gpu")
STATE = ("frontend_state.json", "frontend_start.lock", "desktop_instance.json", "desktop_instance.lock",
         "native_update_auth.json", "native_update_auth.lock", "startup-scene.json",
         "course_tools_auth.json", "course_tools_auth.lock", "desktop_navigation.lock", "desktop_recovery.lock",
         "asr_status_cache.json", "asr_status_cache.lock", "asr_status_cache.tmp", "course_tools_auth.tmp", "desktop_ready.json")
UPDATES = ("state.json", "state.lock", "feed.json", "transaction.json", "install-plan.json",
           "helper-ready.json", "worker-error.json", "install.lock")
DATA = (*CONFIG_FILES, "asr_storage.json", "asr_storage.lock", "application_data_migration.json",
        "application-data.lock", "storage_migration.json", "ai_providers.json.lock")
LIBRARY = ("project.db", "project.db-wal", "project.db-shm", "project.db-journal",
           ".project.db.backend.lock", "video-library.lock", "video-library-rename.json",
           "video-library-recycle.lock", "video-library-recycle.json", "cache-cleanup.lock")


def clean_path(path):
    path = Path(path).absolute()
    if ".." in path.parts:
        raise ValueError("路径含有上级目录。")
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"检测到链接或目录联接，未继续：{component}")
    return path


def names(path):
    return sorted(path.iterdir()) if clean_path(path).is_dir() else ()


def setup_install(root):
    """Never execute an UninstallString from the registry. Match this exact Inno install."""
    import winreg
    try:
        handle = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY, 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        handle = None
    if handle is not None:
        with handle:
            location = Path(winreg.QueryValueEx(handle, "InstallLocation")[0])
            if location.is_absolute() and location == root:
                exe = root / "unins000.exe"
                command = winreg.QueryValueEx(handle, "UninstallString")[0]
                if command.casefold() not in (str(exe).casefold(), f'"{exe}"'.casefold()) or not all(
                    clean_path(root / name).is_file() for name in ("unins000.exe", "unins000.dat")
                ):
                    raise ValueError("Windows 卸载记录与此安装不一致，未运行任何卸载程序。")
                return str(winreg.QueryValueEx(handle, "DisplayVersion")[0])
    if (root / SETUP_RECORD).exists() or any(p.name.lower().startswith("unins")
            and p.suffix.lower() in {".exe", ".dat"} for p in names(root)):
        raise ValueError("这个安装有 Setup 文件，但 Windows 未登记此位置。请先核对安装位置。")
    return None


def read_record(root, record, cfg):
    from classcue.updates.security import MAX_METADATA, validate_inventory, verify
    path = clean_path(root / record)
    if path.stat().st_size > MAX_METADATA:
        raise ValueError("发行清单过大。")
    payload = verify(json.loads(path.read_bytes()), cfg["public_key"])
    validate_inventory(payload)
    if payload.get("repository") != REPOSITORY:
        raise ValueError("不是此产品的签名清单。")
    return payload


def external_paths(root, settings):
    values = [settings.get(key) for key in (
        "application_data_root", "library_data_dir", "video_library_dir", "media_storage_root",
        "log_dir", "storage_root", "audio_cache_dir",
    )]
    identity = settings.get("library_identity") or {}
    if isinstance(identity, dict):
        values.extend(identity.get(key) for key in ("database", "slides_dir"))
        transfer = identity.get("device_transfers") or {}
        if isinstance(transfer, dict):
            values.append(transfer.get("directory"))
            values.extend(transfer.get("previous_databases") or [])
    if os.environ.get("CLASSROOM_DATA_ROOT"):
        values.append(os.environ["CLASSROOM_DATA_ROOT"])
    for record in ("application_data_migration.json", "storage_migration.json"):
        journal = clean_path(root / "data" / record)
        if journal.is_file():
            data = json.loads(journal.read_bytes())
            if isinstance(data, dict):
                values.extend(data.get(key) for key in ("source_database", "source_config", "destination"))
                for side in ("old_settings", "settings"):
                    previous = data.get(side)
                    if isinstance(previous, dict):
                        values.extend(previous.get(key) for key in (
                            "storage_root", "log_dir", "audio_cache_dir", "video_library_dir", "media_storage_root"))
    return sorted({str(Path(item)) for item in values if isinstance(item, str) and Path(item).is_absolute()
                   and not Path(item).is_relative_to(root)})


def build_plan(root, installed_version=None, *, include_models=False):
    root = clean_path(root)
    if root == Path(root.anchor) or any((p / ".git").exists() for p in (root, *root.parents)):
        raise ValueError("源码工作区或磁盘根目录不允许卸载。")
    clean_path(root / "release_config.json")
    clean_path(root / "data/asr_storage.json")
    cfg = config(root)
    if cfg["repository"] != REPOSITORY or cfg["public_key"] != OFFICIAL_KEY:
        raise ValueError("不是 ClassCue-AI 的正式发行。")
    current = read_record(root, MARKER, cfg)
    for relative, key, terminal in (
        ("data/application_data_migration.json", "status", {"completed", "cancelled", "failed"}),
        ("data/storage_migration.json", "phase", {"completed", "failed", "interrupted"}),
        (".runtime/updates/transaction.json", "status", {"completed", "rolled_back", "failed"}),
    ):
        journal = clean_path(root / relative)
        if journal.is_file() and json.loads(journal.read_bytes()).get(key) not in terminal:
            raise ValueError(f"有未完成的迁移或升级，请先完成恢复：{relative}")
    files, trees, dirs = {}, set(), set()
    settings = locations.read_configuration(root)
    privileged = {
        "storage_root": root, "library_data_dir": root / "data/library", "log_dir": root / ".runtime/logs",
        "video_library_dir": root / "data/library/videos", "audio_cache_dir": root / "data/library/temporary_audio",
    }
    custom = [Path(settings[k]) for k in (*privileged, "application_data_root", "media_storage_root")
              if isinstance(settings.get(k), str) and Path(settings[k]).is_absolute()
              and Path(settings[k]).is_relative_to(root) and Path(settings[k]) != privileged.get(k)]
    if root in custom:
        raise ValueError("安装根被用作自定义数据目录，无法安全确认清理范围。")

    def add(path, checksum=""):
        path = clean_path(path)
        if any(path.is_relative_to(other) for other in custom):
            return
        rel = path.relative_to(root).as_posix()
        if path.is_file():
            files[rel] = checksum
            for parent in path.relative_to(root).parents:
                if parent != Path("."):
                    dirs.add(parent.as_posix())
        elif path.exists():
            raise ValueError(f"预期文件的位置是目录，未删除：{rel}")

    def tree(path):
        if not any(path.is_relative_to(other) or other.is_relative_to(path) for other in custom) and clean_path(path).is_dir():
            rel = path.relative_to(root)
            trees.add(rel.as_posix())
            dirs.update(p.as_posix() for p in rel.parents if p != Path("."))

    for name, checksum in current["files"].items():
        path = clean_path(root / name)
        if not path.is_file() or digest(path) != checksum:
            raise ValueError(f"发行文件缺失或已改动，未卸载：{name}")
        add(path, checksum)
        if path.suffix == ".py":
            for cache in names(path.parent / "__pycache__"):
                if re.fullmatch(re.escape(path.stem) + r"\.cpython-\d+(?:\.opt-[12])?\.pyc", cache.name):
                    add(cache)
    if set(current["files"]) - set(files):
        raise ValueError("自定义数据目录与发行程序重叠，不能安全卸载。")
    add(root / MARKER, digest(root / MARKER))
    if installed_version is not None:
        # Never run unins*.exe or replay an externally editable uninstall log.
        # Inno deploys files, two per-user shortcuts and one uninstall entry.
        # Its application files are already covered by the CURRENT signed list.
        receipt = clean_path(root / SETUP_RECORD)
        if not receipt.is_file():
            raise ValueError("这是旧版 Setup 安装，缺少卸载器身份回执。为避免误删，请使用 Windows 设置中的常规卸载。")
        hashes = receipt.read_text(encoding="ascii").lower().splitlines()
        if len(hashes) != 2 or not all(HEXDIGEST.fullmatch(h) for h in hashes):
            raise ValueError("Windows 安装回执无效。")
        for name, sha in zip(("unins000.exe", "unins000.dat"), hashes):
            obj = clean_path(root / name)
            if not obj.is_file() or digest(obj) != sha:
                raise ValueError("Windows 卸载组件已改变，未继续。")
            add(obj, sha)
        add(receipt, digest(receipt))

    runtime, data = root / ".runtime", root / "data"
    ext = sorted(set(external_paths(root, settings)) | {str(p) for p in custom})
    for name in STATE:
        add(runtime / name)
    from classcue.desktop.install_receipt import NAME, PROFILE_RECORD, owned, owned_profile
    profile = owned_profile(root)
    if profile is not None:
        tree(profile)  # uniquely created per-install WebView2 user-data folder only
        add(root / PROFILE_RECORD)
    add(root / (NAME + ".lock"))
    for item in owned(root):
        # Model environments are separately confirmable (other copies could share them).
        if include_models or not any(item.is_relative_to(runtime / n) for n in ASR_ENV):
            add(item)
    host = runtime / "desktop-host"
    host_record = clean_path(host / "build.json")
    if host_record.is_file():
        try:
            proof = json.loads(host_record.read_bytes())
        except (ValueError, UnicodeError):
            proof = {}
        if (isinstance(proof, dict) and HEXDIGEST.fullmatch(str(proof.get("inputs", "")))
                and HEXDIGEST.fullmatch(str(proof.get("exe", "")))):
            binary = clean_path(host / "ClassCue-AI.exe")
            if binary.is_file() and digest(binary) == proof["exe"]:
                add(binary, proof["exe"])
                add(host_record, digest(host_record))
                for name in ("python-runtime.txt", "host-error.log"):
                    add(host / name)
    for name in ("desktop-prepare.log", "desktop-prepare-error.log", "asr-setup-verify.log"):
        add(runtime / "logs" / name)
    for p in names(runtime / "pickers"):
        if re.fullmatch(r"picker-[a-z0-9_]{8}\.json", p.name):
            add(p)
    for p in names(runtime / "logs"):
        if re.fullmatch(r"(?:api|launcher|desktop|backend-\d+|[\w-]+-(?:worker|install|bootstrap|download|vad-error))\.log(?:\.\d+)?", p.name):
            add(p)
    for p in names(runtime / "install-cache"):
        if p.suffix == ".owner" and not p.stem.startswith("semantic-search") and clean_path(p).is_file():
            if p.read_text(encoding="utf-8-sig").strip() == "ClassCue installer cache v1":
                tree(p.with_suffix(""))
                add(p)
                add(p.with_suffix(".verified"))
    for name in UPDATES:
        add(runtime / "updates" / name)
    proofs = [current["files"]]
    update_ids = set()
    for name in ("transaction.json", "install-plan.json"):
        evidence = clean_path(runtime / "updates" / name)
        if evidence.is_file():
            obj = json.loads(evidence.read_bytes())
            if isinstance(obj, dict) and re.fullmatch(r"[a-f0-9]{32}", str(obj.get("id", ""))):
                update_ids.add(obj["id"])
    for p in names(runtime / "updates"):
        archive = re.fullmatch(r"\d+\.\d+\.\d+-([a-f0-9]{64})\.zip", p.name)
        if archive and clean_path(p).is_file() and digest(p) == archive[1]:
            add(p, archive[1])
    # The updating subsystem uses GUIDs for directories, but a name alone
    # is not an ownership record; delete only a recorded, signed payload.
    for tx in update_ids:
        stage = runtime / "updates/staging" / tx
        envelope = clean_path(stage / MARKER)
        if envelope.is_file():
            staged = read_record(stage, MARKER, cfg)
            proofs.append(staged["files"])
            for relative, sha in staged["files"].items():
                p = clean_path(stage / relative)
                if p.is_file() and digest(p) == sha:
                    add(p, sha)
            add(envelope, digest(envelope))
    for backup in names(runtime / "updates/backups"):
        if re.fullmatch(r"[0-9a-f]{32}", backup.name) and clean_path(backup / MARKER).is_file():
            previous = read_record(backup, MARKER, cfg)
            proofs.append(previous["files"])
            for name, checksum in previous["files"].items():
                obj = clean_path(backup / name)
                if obj.is_file() and digest(obj) == checksum:
                    add(obj, checksum)
            add(backup / MARKER, digest(backup / MARKER))
            completion = clean_path(backup / "backup-state.json")
            if completion.is_file():
                state = json.loads(completion.read_bytes())
                if state.get("id") == backup.name and state.get("status") == "complete":
                    add(completion, digest(completion))
                    if state.get("database_backed_up") is True:
                        add(backup / "library-backup.sqlite3")
    for tx in update_ids:
        helper = runtime / "updates/helper" / tx
        if clean_path(helper).is_dir():
            for relative in ("worker.py", "pyproject.toml", "classcue/__init__.py", "classcue/paths.py",
                             "classcue/storage/__init__.py", "classcue/storage/database_lease.py",
                             "classcue/updates/__init__.py", "classcue/updates/install.py",
                             "classcue/updates/center.py", "classcue/updates/version.py", "classcue/updates/security.py"):
                p = clean_path(helper / relative)
                if not p.is_file():
                    continue
                source = "scripts/app_update_worker.py" if relative == "worker.py" else relative
                expected = {v[source] for v in proofs if source in v}
                if expected:
                    actual = digest(p)
                    if actual in expected:
                        add(p, actual)
    for name in DATA:
        add(data / name)
    for p in names(data / "ai_keys"):
        if p.suffix in {".dpapi", ".disabled"} and HEXDIGEST.fullmatch(p.stem):
            add(p)
    library = data / "library"
    for name in LIBRARY:
        add(library / name)
    # Imported videos may be the user's last copies. Only database-registered,
    # byte-identical files under the default local managed video directory qualify.
    db = clean_path(library / "project.db")
    if db.is_file():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as cn:
            for path, checksum in cn.execute("SELECT video_path, content_hash FROM videos"):
                video = Path(path)
                if video.is_absolute() and video.is_relative_to(library / "videos") and HEXDIGEST.fullmatch(checksum or ""):
                    add(video, checksum)
            tables = {row[0] for row in cn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "question_captures" in tables and Path(locations.library_scope(root, db)) == library:
                for cid, sha in cn.execute("SELECT id,image_hash FROM question_captures"):
                    if re.fullmatch(r"[a-f0-9]{32}", str(cid)) and HEXDIGEST.fullmatch(sha or ""):
                        add(library / "question-captures" / (cid + ".image"), sha)
            if "material_documents" in tables and Path(locations.library_scope(root, db)) == library:
                for resource, sha in cn.execute("SELECT resource,sha256 FROM material_documents"):
                    if (isinstance(resource, str) and re.fullmatch(
                            r"[0-9a-f]{32}/original\.(?:pdf|jpe?g|png|webp|md|docx)", resource, re.I)
                            and HEXDIGEST.fullmatch(sha or "")):
                        add(library / "materials" / resource, sha)
            if "video_slides" in tables:
                for name, sha in cn.execute("SELECT image_path,image_hash FROM video_slides"):
                    parts = PurePosixPath(name).parts if isinstance(name, str) else ()
                    if (len(parts) >= 2 and HEXDIGEST.fullmatch(parts[0]) and HEXDIGEST.fullmatch(sha or "")
                            and all(re.fullmatch(r"[\w.-]+", part) and part not in {".",".."} for part in parts)):
                        add(library / "slides" / name, sha)
    audio = library / "temporary_audio"
    for item in names(audio):
        if re.fullmatch(r"[a-f0-9]{64}\.(?:wav|lock)", item.name):
            add(item)
        elif item.name in {"thumbnails", "search-previews"}:
            for preview in names(item):
                if re.fullmatch(r"[a-f0-9]{64}\.(?:jpg|lock)", preview.name):
                    add(preview)
    for name in ("journal.sqlite", "journal.sqlite-shm", "journal.sqlite-wal", "journal.sqlite-journal", "identity.dpapi"):
        add(library / "device-transfers" / name)
    transfer_db = clean_path(library / "device-transfers/journal.sqlite")
    if transfer_db.is_file():
        with closing(sqlite3.connect(transfer_db.as_uri() + "?mode=ro", uri=True)) as cn:
            for tid, raw in cn.execute("SELECT id, body FROM tasks"):
                if not re.fullmatch(r"[a-f0-9]{32}", tid):
                    continue
                record = json.loads(raw)
                for item in record.get("offer", {}).get("items", []):
                    item_id = item.get("id", "")
                    sha = item.get("study", {}).get("sha256", "")
                    if HEXDIGEST.fullmatch(item_id) and HEXDIGEST.fullmatch(sha):
                        add(library / "device-transfers/tasks" / tid / (item_id + ".studyshare"), sha)
    # A read-only SQLite connection can create WAL sidecars; enumerate after
    # releasing our reads. The default library is the only database we delete.
    for name in LIBRARY:
        add(library / name)
    for suffix in ("-wal", "-shm", "-journal"):
        add(transfer_db.with_name(transfer_db.name + suffix))
    # Individual model files (not models/asr as a whole); keep foreign files,
    # external roots and old embedding/semantic-search state without ownership.
    from classcue.video_transcription.models import MODELS, RETIRED_MODELS
    for model in {**MODELS, **RETIRED_MODELS}.values():
        directory = root / "models/asr" / model.id
        marker = clean_path(directory / "ready.json")
        if not marker.is_file():
            continue
        record = json.loads(marker.read_bytes())
        comps = dict(model.repositories)
        if record.get("repositories") != comps or not isinstance(record.get("files"), dict):
            continue
        model_digests = record.get("sha256")
        incomplete = False
        for name, size in record["files"].items():
            parts = PurePosixPath(name).parts
            if (len(parts) < 2 or parts[0] not in comps or ".." in parts or "\\" in name
                    or any(":" in p for p in parts) or "/".join(parts) != name):
                raise ValueError("模型清单中的路径无效。")
            f = clean_path(directory / name)
            if include_models and f.is_file():
                expected = model_digests.get(name) if isinstance(model_digests, dict) else None
                if (isinstance(expected, str) and HEXDIGEST.fullmatch(expected)
                        and f.stat().st_size == size and digest(f) == expected):
                    add(f, expected)
                else:
                    # Old size-only inventories can list a bystander's file.
                    # Keep both it and the metadata for manual identification.
                    incomplete = True
        if not include_models:
            ext.append(str(directory))
            continue
        if not incomplete:
            add(marker, digest(marker))
        add(root / "models/asr/.locks" / (model.id + ".lock"))
    if include_models:
        from classcue.storage import torch_packages as torch
        candidates = [root / n for n in files if n.startswith(".runtime/") and "/site-packages/" in n]
        for package, variant in torch.WHEEL_HASHES:
            wheel = runtime / "wheels" / torch.wheel_name(package, variant)
            if clean_path(wheel).is_file():
                add(wheel, torch.WHEEL_HASHES[package, variant])
        for image in torch.unused_images(runtime, candidates, include_orphans=True):
            for (package, variant), expected in torch.WHEEL_HASHES.items():
                if image.name != f"{package}-{torch.VERSION}+{variant}":
                    continue
                recorded = torch._package_files(image, package, variant, expected)
                if recorded:
                    for item in recorded.values():
                        add(item)
                    add(image / "verified.json")
    # Known nonexclusive resources are reported as concrete locations, not as
    # an assertion that a generic runtime directory was completely removed.
    attention = [root / ".env", root / ".venv", root / "models/embeddings", root / "models/asr",
                 runtime / "cache", runtime / "desktop-host", runtime / "wheels", runtime / "torch-packages", runtime / "sources",
                 runtime / "webview", runtime / "venv", runtime / "python", runtime / "updates/backups",
                 runtime / "updates/staging", runtime / "updates/helper", runtime / "updates", data / "qwen_jobs", data / "firered_jobs",
                 library / "temporary_audio", library / "materials", library / "device-transfers"]
    for env in (*ASR_ENV, "semantic-search", "semantic-search-cpu", "semantic-search-cuda"):
        attention.extend(runtime / (env + suff) for suff in ("", ".previous", ".incomplete"))
    retained = [p.relative_to(root).as_posix() for p in attention if os.path.lexists(p)]
    # Never use link targets or globally scan the home directory. Empty owned
    # parent directories may be removed; arbitrary files in them must survive.
    return dict(root=str(root), setup=installed_version, files=files, trees=sorted(trees),
                dirs=sorted(dirs, key=lambda x: (-len(Path(x).parts), x)), external=ext,
                marker=files[MARKER], retained=retained)


def prepare_review(root, plan, state):
    """Freeze a read-only review before presenting destructive confirmation."""
    # A durable per-user recovery location, not a sweeping %TEMP% cleanup.
    recovery = clean_path(Path(os.environ["LOCALAPPDATA"]) / "ClassCue-AI-Uninstall")
    recovery.mkdir(exist_ok=True)
    state.workspace = workspace = clean_path(Path(tempfile.mkdtemp(prefix="ClassCue-Uninstall-", dir=recovery)))
    if workspace.is_relative_to(root):
        raise ValueError("卸载助手不能位于安装目录内；请恢复系统临时目录后重试。")
    for name in ("uninstall_worker.ps1", "uninstall_entries.cs"):
        shutil.copyfile(clean_path(root / "scripts" / name), workspace / name)
        if digest(workspace / name) != plan["files"].get("scripts/" + name):
            raise ValueError("卸载助手在准备期间被改动，已取消。")
    # Keep the worker outside the installation, with no app interpreter/DLL,
    # open log, current directory or launcher to hold the installation open.
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    state.worker = worker = subprocess.Popen([str(powershell), "-NoProfile", "-NoLogo", "-STA", "-ExecutionPolicy",
                               "Bypass", "-File", str(workspace / "uninstall_worker.ps1"), str(os.getpid())],
                              stdin=subprocess.PIPE, cwd=workspace.parent,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    worker.stdin.write((json.dumps(plan, ensure_ascii=True) + "\n").encode("ascii"))
    worker.stdin.flush()
    deadline = time.monotonic() + 300
    while not (workspace / "ready").exists():
        if worker.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError("卸载助手未能就绪，没有开始卸载。")
        time.sleep(.1)


def run_uninstall(lifecycle, ui, root):
    if os.name != "nt":
        raise RuntimeError("完整卸载只在 Windows 正式桌面版提供。")
    from classcue.desktop.runtime import http_json
    with lifecycle.guard:
        if (not lifecycle.ready or lifecycle.starting or lifecycle.exiting or lifecycle.unsaved_changes
                or lifecycle.dialog):
            raise RuntimeError("请先保存编辑、关闭弹窗，等待服务就绪。")
        lifecycle.exiting = True
    services = lifecycle.services
    from types import SimpleNamespace
    state = SimpleNamespace(workspace=None, worker=None)
    sealed = stopped = armed = False
    marker = root / PENDING
    marked = False
    try:
        services.status()
        owner = ctypes.c_void_p(ui.window.native.Handle.ToInt64())
        plan = build_plan(root, setup_install(root))
        include_models = False
        if (clean_path(root / "models/asr").is_dir() or any((root / ".runtime" / n).is_dir() for n in ASR_ENV)):
            text = (f"此安装目录有本地语音模型：{root / 'models/asr'}\n"
                    "其他 ClassCue 副本可能会共用模型及其运行环境。只有确认没有其他副本使用，且其中没有自行添加的文件时，"
                    "才选择“是”以清除模型清单中的文件。选择“否”会保留模型并继续卸载。")
            include_models = ctypes.windll.user32.MessageBoxW(owner, text, "是否清除本地模型？", 0x134) == 6
            if include_models:
                plan = build_plan(root, setup_install(root), include_models=True)
        prepare_review(root, plan, state)
        workspace, worker = state.workspace, state.worker
        extra = "\n以下自定义、外置或可能共享的位置仅列出，不会删除：\n" + "\n".join(plan["external"]) if plan["external"] else ""
        warning = (f"彻底卸载此份 ClassCue-AI？\n\n安装目录：{root}\n"
                   "会永久删除本目录内已识别的程序、课程数据库、已登记的视频、设置和密钥、"
                   "有归属记录的私有运行环境、缓存、日志与更新备份。若曾启用导入后删除原件，这可能是唯一副本；请确认其他安装不共用本库。"
                   "\n请先备份；如果其他副本共用此处的模型，请先迁出。外部原片、导出、共享组件和无法确认归属的内容保留。"
                   + extra + "\n\n确定已备份并退出卸载？")
        if ctypes.windll.user32.MessageBoxW(owner, warning, "ClassCue-AI · 不可撤销", 0x134) != 6:
            return {"cancelled": True}
        if lifecycle.unsaved_changes or lifecycle.starting or not lifecycle.ready or lifecycle.dialog:
            raise RuntimeError("确认期间桌面状态发生变化，请保存未完成的编辑。")
        http_json(f"{services.origin}/api/updates/prepare-uninstall", method="POST", payload={},
                  token=services.update_token, timeout=15)
        sealed = True
        with marker.open("x", encoding="ascii") as f:
            marked = True
            f.write(workspace.name)
        services.stop(cancel=False)
        stopped = True
        final_plan = build_plan(root, setup_install(root), include_models=include_models)
        if (final_plan["marker"] != plan["marker"] or final_plan["external"] != plan["external"] or
                (set(final_plan["files"]) - set(plan["files"]) - {
                    "data/library/project.db-wal", "data/library/project.db-shm",
                    "data/library/device-transfers/journal.sqlite-wal",
                    "data/library/device-transfers/journal.sqlite-shm",
                    "data/library/device-transfers/journal.sqlite-journal"})):
            raise RuntimeError("确认后数据或发行版本发生变化，请重新检查卸载范围。")
        worker.stdin.write((json.dumps(final_plan, ensure_ascii=True) + "\nCONFIRM\n").encode("ascii"))
        worker.stdin.close()
        deadline = time.monotonic() + 600
        while not (workspace / "armed").exists():
            if worker.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("卸载事务未保存，未退出应用。")
            time.sleep(.1)
        armed = True
        lifecycle.destroy()
        return {"ok": True}
    finally:
        if not armed:
            workspace, worker = state.workspace, state.worker
            if worker and worker.poll() is None:
                if not worker.stdin.closed:
                    worker.stdin.close()
                try:
                    worker.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    worker.terminate()
                    worker.wait(timeout=10)
            if marked:
                marker.unlink(missing_ok=True)
            if workspace:
                for name in ("uninstall_worker.ps1", "uninstall_entries.cs", "ready", "armed", "pending.bin", "pending.bin.tmp", "pending.bin.old", "in-use", "Retry.cmd"):
                    (workspace / name).unlink(missing_ok=True)
                if workspace.is_dir():
                    workspace.rmdir()
                try:
                    workspace.parent.rmdir()
                except OSError:
                    pass  # another installation has a pending transaction
            if sealed and not stopped:
                try:
                    http_json(f"{services.origin}/api/updates/cancel-install", method="POST", payload={},
                              token=services.update_token)
                except OSError:
                    pass
            lifecycle.exiting = False
            if stopped:
                lifecycle.start()
