"""Real export -> conservative signed-install uninstall plan; synthetic library only."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from classcue.desktop import uninstall
from classcue.storage import study_exports as ownership
from classcue.updates.security import digest
from tests.test_complete_uninstall import install, put
from tests.test_desktop_study_export import launch, pick, seed, spec


def rel(p, root):
    return p.relative_to(root).as_posix()


def receipt_for(root, name):
    return next(p for p in (root / ownership.LEDGER).glob("*.json")
                if json.loads(p.read_bytes())["row"].get("name") == name)


def generated(root, name="测试学习包.studyshare", *, created=True):
    directory = ownership.default_export_directory(root)
    if not directory.exists():
        directory.mkdir(parents=True)
        if created:
            ownership.record_default_directory(root, directory, directory_stat=directory.stat())
    p = put(directory / name, b"receipt-planning-test")
    ownership.record_default_export(root, p, directory_stat=directory.stat(), file_stat=p.stat(),
                                    size=p.stat().st_size, sha256=digest(p))
    return p


def test_native_single_folder_and_custom_exports_to_real_uninstaller(install, launch, tmp_path):
    root = install; outside = tmp_path / "给同学"; outside.mkdir()
    with launch(root, *seed(root)) as d:
        saved = [Path(d.api.save_study_export(spec(d, kind))["path"]) for kind in ("single", "folder")]
        pick(d, outside)
        custom = Path(d.api.save_study_export(spec(d, "folder"))["path"])
        pick(d, saved[0].parent)  # Explicitly selecting the same path is not a managed-default export.
        opted_in_location = Path(d.api.save_study_export(spec(d, "single"))["path"])
        assert custom.is_file() and custom.parent == outside and all(p.is_file() for p in saved)
        assert all(p.parent == root / "data/library/exports" for p in saved) and opted_in_location.parent == saved[0].parent
    manual = put(saved[0].parent / "同学的分享.studyshare", saved[0].read_bytes())
    nested = put(saved[0].parent / "我的笔记" / "讲义.pdf")
    before = {p: digest(p) for p in (manual, nested, custom, opted_in_location, *saved)}
    for models in (True, False):
        complete = uninstall.build_plan(root, include_models=models)
        assert all(complete["files"][rel(p, root)] == before[p] and rel(p,root) in complete["user_files"] for p in saved)
        assert not any(rel(p,root) in complete["files"] for p in (manual, nested, opted_in_location))
        assert rel(saved[0].parent, root) not in complete["dirs"] and rel(saved[0].parent,root) in complete["retained"]
        assert str(custom) not in complete["files"] and not any("exports" in item for item in complete["trees"])
    kept = uninstall.build_plan(root, include_data=False)
    assert not any("study-export-receipts" in a or "/exports/" in a for a in (*kept["files"], *kept["trees"], *kept["dirs"]))
    assert before == {p: digest(p) for p in before}  # preview was read-only


def test_owned_directory_only_if_created_and_empty_after_owned_files(install):
    p = generated(install); plan = uninstall.build_plan(install)
    assert rel(p, install) in plan["user_files"] and rel(p.parent,install) in plan["dirs"]
    p.unlink()  # deleting or moving the file manually does not expand the later inventory
    plan = uninstall.build_plan(install)
    assert rel(p.parent,install) in plan["dirs"] and rel(p, install) not in plan["files"]


@pytest.mark.parametrize("change", ["edited", "replace-identical", "corrupt-record", "copied-receipt", "foreign-directory", "link"])
def test_uncertain_receipts_or_files_are_kept(install, tmp_path, change):
    p = generated(install, created=False)  # a pre-existing default directory is not app-owned
    foreign = tmp_path / "个人文件"; original = p.read_bytes()
    if change == "edited":
        p.write_bytes(b"user-edited")
    elif change == "replace-identical":
        p.rename(foreign); shutil.copy2(foreign, p)
    elif change == "corrupt-record":
        receipt_for(install,p.name).write_text("{incomplete")
    elif change == "copied-receipt":
        receipt = receipt_for(install,p.name); receipt.rename(foreign); shutil.copy2(foreign, receipt)
    elif change == "foreign-directory":
        p.parent.rename(foreign); p.parent.mkdir(); shutil.copy2(foreign / p.name,p)
    else:
        p.parent.rename(foreign)
        if os.name == "nt":
            subprocess.run(["cmd","/c","mklink","/J",str(p.parent),str(foreign)],check=True,capture_output=True)
        else:
            p.parent.symlink_to(foreign,target_is_directory=True)
    plan = uninstall.build_plan(install)
    assert rel(p,install) not in plan["files"] and rel(p.parent,install) not in plan["dirs"]
    assert rel(p.parent,install) in plan["retained"] and p.is_file()
    assert p.read_bytes() == (b"user-edited" if change == "edited" else original)


def test_data_migration_keeps_old_local_and_external_default_scopes_without_adopting(install, tmp_path):
    root = install; old = generated(root)
    target = tmp_path / "新项目" / "library"
    put(root / "data/asr_storage.json", json.dumps({"library_data_dir":str(target),
                                                   "application_data_root":str(target.parent)}).encode())
    active = generated(root,"迁移后.studybundle")
    assert old.parent != active.parent and active.parent == target / "exports" and old.is_file()
    plan = uninstall.build_plan(root)
    assert str(active.parent) in plan["external"] and rel(old.parent,root) in plan["retained"]
    assert rel(old,root) not in plan["files"] and not any("新项目" in x for x in plan["files"])
    # Restore original configuration; an old external receipt remains a location to report, not to open/unlink.
    (root / "data/asr_storage.json").write_text("{}")
    active.parent.rename(tmp_path / "已移走")  # location now missing
    plan = uninstall.build_plan(root)
    assert rel(old,root) in plan["user_files"] and str(active.parent) in plan["external"]
    assert not active.parent.exists()


def test_concurrent_receipts_are_individual_and_manual_does_not_get_adopted(install):
    from concurrent.futures import ThreadPoolExecutor
    directory = ownership.default_export_directory(install)
    directory.mkdir(parents=True)  # existing personal directory
    original = put(directory/"手放.studyshare")
    with ThreadPoolExecutor(max_workers=5) as pool:
        files = list(pool.map(lambda n: generated(install,f"{n}.studybundle",created=False),range(10)))
    plan = uninstall.build_plan(install)
    assert all(rel(p,install) in plan["user_files"] for p in files)
    assert rel(original,install) not in plan["files"] and rel(directory,install) not in plan["dirs"]
