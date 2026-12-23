"""End-to-end directory/receipt checks using a disposable installation and loopback API."""
import asyncio
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from PIL import Image
from pypdf import PdfReader

import api.main as main
from classcue.desktop import uninstall
from classcue.storage import business_temp as scratch, study_exports as exports
from tests.test_complete_uninstall import install
from tests.test_desktop_study_export import desktop, launch, pick, seed


def test_pdf_from_real_server_opens_saved_file_and_tracks_only_default_files(install, launch, tmp_path, monkeypatch):
    project = install
    with launch(project, *seed(project)) as d:
        slides = d.data / "slides"
        slides.mkdir(exist_ok=True)
        Image.new("RGB", (64, 32), "red").save(slides / "page.jpg")
        row = {"start_ms": 0, "end_ms": 3000, "representative_ms": 2000, "image_path": "page.jpg",
               "image_hash": "page", "duration_ms": 3000, "retention_class": "primary", "confidence": .9,
               "roi_json": "{}", "extraction_version": "test", "is_llm_preferred": True}
        d.store.replace_video_slides(d.video, [row])
        spools = []
        real_spool = main.SpooledTemporaryFile
        def spool(**kwargs):
            assert kwargs["max_size"] == 8 * 1024 * 1024
            assert kwargs["dir"] == project / scratch.RELATIVE
            item = real_spool(**{**kwargs, "max_size": 64})  # Real PDF forces the disk branch.
            spools.append(item)
            return item
        monkeypatch.setattr(main, "SpooledTemporaryFile", spool)
        def save():
            return d.api.save_study_export(dict(kind="slide_pdf", video_id=d.video, mode="preferred_pages",
                        filename_stem="课程 - PPT 页面精选", library_id=d.scope["library_id"], request_id=uuid4().hex))
        one, two = save(), save()
        assert Path(one["path"]) == d.default / "课程 - PPT 页面精选.pdf"
        assert Path(two["path"]) == d.default / "课程 - PPT 页面精选 (2).pdf"
        pdf = PdfReader(one["path"])
        assert len(pdf.pages) == 1 and "@ 00:00:02" in pdf.pages[0].extract_text()
        assert d.api.open_study_export_folder(two["receipt"]) == {"ok": True}
        d.explorer.assert_called_with(str(d.default), "explore")
        page = d.client.get(f"/api/videos/{d.video}/slides/export", params={"library_id":"old-library"})
        assert page.status_code == 409
        custom = tmp_path / "自己选择的目录"; custom.mkdir()
        pick(d, custom); external = save()
        assert Path(external["path"]).parent == custom
        assert all(item._rolled and item.closed for item in spools)
        # A copied-in file with the same format, the edited export and the selected
        # external export are not application-owned.
        personal = d.default / "我的讲义.pdf"
        personal.write_bytes(b"local document")
        Path(two["path"]).write_bytes(b"edited version")
        plan = uninstall.build_plan(project, include_models=True)
        eligible = {project / name for name in plan["files"]}
        assert Path(one["path"]) in eligible
        assert not {personal, Path(two["path"]), Path(external["path"])} & eligible
        assert not list((project / exports.LEDGER).glob("*.pin"))
        assert not list(d.default.glob("*.part"))


def test_pdf_spool_closed_even_if_connection_drops_between_chunks():
    stream = BytesIO(b"a" * (70 * 1024))
    app = main._PdfResponse(stream, media_type="application/pdf")
    async def send(message):
        if message.get("body"):
            raise OSError("disconnected")
    async def unused():
        raise AssertionError("ASGI 2.4 does not need a receive loop")
    from starlette.requests import ClientDisconnect
    with pytest.raises(ClientDisconnect):
        asyncio.run(app({"type":"http", "asgi":{"spec_version":"2.4"}}, unused, send))
    assert stream.closed


def test_scratch_success_error_and_manual_neighbor(tmp_path):
    project = tmp_path / "安装"; project.mkdir()
    for leaf in ("timeline.wav", "speech.json", "output.log"):
        before = scratch.temp_root(project)
        with pytest.raises(RuntimeError, match="stop"):
            with scratch.WorkDirectory(leaf, project=project) as name:
                path = Path(name)
                assert path.parent == before
                (path / leaf).write_bytes(b"partial work")
                personal = path / "mine"; personal.write_bytes(b"do not delete")
                raise RuntimeError("stop")
        assert not (path / leaf).exists() and personal.read_bytes() == b"do not delete"
    foreign = tmp_path / "unrelated"; foreign.mkdir()
    (foreign / ".runtime/business-temp").mkdir(parents=True)
    with pytest.raises(ValueError, match="确认归属"):
        scratch.WorkDirectory("output.log", project=foreign)


def test_actual_worker_exit_preserves_unknown_and_captures_only_interrupted_files(install, tmp_path):
    root = install
    exports_dir = root / "data/library/exports"; exports_dir.mkdir(parents=True)
    script = """
import os, sys
from pathlib import Path
from classcue.storage.business_temp import WorkDirectory
from classcue.desktop.study_export import _staging, _pinned
root = Path(sys.argv[1])
job = WorkDirectory('timeline.wav', project=root)
(Path(job.name)/'timeline.wav').write_bytes(b'partial timeline')
directory = root / 'data/library/exports'
with _pinned(directory) as fd:
    with _staging(directory, fd, project=root, directory_stat=directory.stat()) as stage:
        stage.output.write(b'partial package')
        stage.output.flush()
        os._exit(0)
"""
    subprocess.run([sys.executable, "-c", script, str(root)], check=True)
    wav, = (root / scratch.RELATIVE).glob("job-*/timeline.wav")
    part, = exports_dir.glob(".classcue-*.part")
    other = exports_dir / (".classcue-" + uuid4().hex + ".part"); other.write_bytes(b"mine")
    adjacent = wav.parent / "unrelated.txt"; adjacent.write_text("mine")
    def planned(**kwargs):
        plan = uninstall.build_plan(root, **kwargs)
        return {root / name for name in plan["files"]}
    complete = planned(include_models=True)
    assert {wav, part} <= complete and not {other, adjacent} & complete
    assert not {wav, part} & planned(include_data=False)
    # A file deliberately replaced at an old name is not the one the receipt saw.
    for path in (wav, part):
        path.rename(path.with_suffix(".old"))
        path.write_bytes(b"user replacement")
    assert not {wav, part, other, adjacent} & planned(include_models=True)
