import errno
import base64
import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest

from classcue.storage import torch_packages as packages
from classcue.storage.cleanup_progress import cleanup_directories


def fixture_wheel(root, monkeypatch):
    cache = root / "wheels"
    cache.mkdir()
    wheel = cache / packages.wheel_name("torch", "cu128")
    distribution = "torch-2.10.0+cu128.dist-info"
    payload = {
        "torch/lib/torch_cuda.dll": b"x" * (1024 * 1024 + 1),
        distribution + "/METADATA": b"Version: 2.10.0+cu128",
    }
    record_name = distribution + "/RECORD"
    rows = []
    for name, data in payload.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append(f"{name},sha256={digest},{len(data)}\n")
    record = ("".join(rows) + f"{record_name},,\n").encode()
    with ZipFile(wheel, "w") as archive:
        for name, data in payload.items():
            archive.writestr(name, data)
        archive.writestr(record_name, record)
    monkeypatch.setitem(packages.WHEEL_HASHES, ("torch", "cu128"), hashlib.sha256(wheel.read_bytes()).hexdigest())
    monkeypatch.setitem(packages.RECORD_HASHES, ("torch", "cu128"), hashlib.sha256(record).hexdigest())
    return wheel


def test_two_environments_reuse_verified_package_and_only_last_cleanup_releases_it(tmp_path, monkeypatch):
    wheel = fixture_wheel(tmp_path, monkeypatch)
    a, b = (tmp_path / name for name in ("first", "second"))
    site_a = a / "Lib" / "site-packages"
    site_b = b / "Lib" / "site-packages"
    with monkeypatch.context() as context:
        context.setattr(packages, "urlopen", lambda *_args, **_kwargs: pytest.fail("No download needed"))
        packages._attach(packages._image(tmp_path, "torch", "cu128"), site_a)
        wheel.unlink()
        packages._attach(packages._image(tmp_path, "torch", "cu128"), site_b)
    dll = Path("torch/lib/torch_cuda.dll")
    assert (site_a / dll).samefile(site_b / dll)
    assert (site_b / dll).stat().st_nlink == 3
    first = packages.storage_stats(tmp_path, [a])
    assert first["shared_bytes"] > 1024**2
    assert cleanup_directories(tmp_path, [(a, "first")], scope="test", shared_runtime=True) == first["reclaimable_bytes"]
    assert (site_b / dll).stat().st_nlink == 2
    last = packages.storage_stats(tmp_path, [b])
    assert last["reclaimable_bytes"] >= last["shared_bytes"] > 1024**2
    assert cleanup_directories(tmp_path, [(b, "last")], scope="test", shared_runtime=True) == last["reclaimable_bytes"]
    assert not list((tmp_path / packages.STORE).iterdir())


def test_failed_replacement_restores_prepared_environment(tmp_path):
    runtime = tmp_path / "environment"
    runtime.mkdir()
    ready = runtime / "ready.json"
    ready.write_text("old environment")
    with pytest.raises(RuntimeError, match="probe failed"):
        with packages.preserve_runtime(runtime):
            runtime.mkdir()
            (runtime / "broken").touch()
            raise RuntimeError("probe failed")
    assert ready.read_text() == "old environment"
    assert not (runtime / "broken").exists()


def test_environment_without_hardlinks_gets_an_independent_copy(tmp_path, monkeypatch):
    fixture_wheel(tmp_path, monkeypatch)
    files = packages._image(tmp_path, "torch", "cu128")
    site = tmp_path / "runtime" / "Lib" / "site-packages"

    def unsupported(*_):
        raise OSError(errno.EXDEV, "different volumes")

    monkeypatch.setattr(Path, "hardlink_to", unsupported)
    packages._attach(files, site)
    dll = Path("torch/lib/torch_cuda.dll")
    assert not (site / dll).samefile(files[dll])
    assert (site / dll).read_bytes() == files[dll].read_bytes()


def test_same_size_corruption_rebuilds_the_shared_image(tmp_path, monkeypatch):
    fixture_wheel(tmp_path, monkeypatch)
    dll = Path("torch/lib/torch_cuda.dll")
    package = packages._image(tmp_path, "torch", "cu128")
    with package[dll].open("r+b") as corrupted:
        corrupted.write(b"y")
    rebuilt = packages._image(tmp_path, "torch", "cu128")
    assert rebuilt[dll].read_bytes() == b"x" * (1024 * 1024 + 1)


def test_interrupted_install_and_failed_retry_keep_previous_environment(tmp_path):
    runtime = tmp_path / "environment"
    backup = runtime.with_name("environment.previous")
    runtime.mkdir()
    backup.mkdir()
    (backup / "ready.json").write_text("old environment")
    (runtime / "pyvenv.cfg").write_text("interrupted candidate")
    packages.recover_runtime(runtime, "environment-setup.lock")
    assert (runtime / "ready.json").read_text() == "old environment"
    assert not (runtime / "pyvenv.cfg").exists()

    with pytest.raises(RuntimeError, match="second attempt failed"):
        with packages.preserve_runtime(runtime):
            runtime.mkdir()
            (runtime / "pyvenv.cfg").write_text("failed retry")
            raise RuntimeError("second attempt failed")
    assert (runtime / "ready.json").read_text() == "old environment"
    assert not backup.exists()
