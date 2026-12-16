"""Prepare an isolated native-desktop QA installation; never copies user data."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.artifacts import artifact_dir, frontend_dist, main_session


def main():
    import av
    import numpy as np
    from classcue.video_store import VideoStore

    project = artifact_dir("desktop", "application")
    for name in ("pyproject.toml", "release_config.json", "uv.lock"):
        shutil.copy2(ROOT / name, project / name)
    for folder in ("classcue", "api", "scripts"):
        shutil.copytree(ROOT / folder, project / folder, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "*.ps1", "*.vbs", "*.cjs",
        ))
    shutil.copytree(ROOT / "assets", project / "assets")
    # Exercise the real shortcut writer, but only create .lnk files inside this
    # disposable installation. Never register keys on the user's desktop/menu.
    shortcut_script = (ROOT / "scripts" / "install_desktop_shortcuts.ps1").read_text(encoding="utf-8-sig")
    for folder in ("Programs", "Desktop"):
        directory = project / "qa-shortcuts" / folder
        directory.mkdir(parents=True)
        shortcut_script = shortcut_script.replace(
            f'$Shell.SpecialFolders.Item("{folder}")', f'(Join-Path $ProjectRoot "qa-shortcuts\\{folder}")',
        )
    assert "SpecialFolders" not in shortcut_script
    (project / "scripts" / "install_desktop_shortcuts.ps1").write_text(shortcut_script, encoding="utf-8-sig")
    shutil.copy2(ROOT / "scripts" / "prepare_desktop_entry.ps1", project / "scripts" / "prepare_desktop_entry.ps1")
    shutil.copy2(ROOT / "scripts" / "desktop_launcher.vbs", project / "scripts" / "desktop_launcher.vbs")
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(project / "scripts" / "install_desktop_shortcuts.ps1"),
         "-ProjectRoot", str(project), "-AppName", "课堂重点复习"],
        check=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    shutil.copytree(frontend_dist(), project / "frontend" / "dist")
    (project / ".runtime").mkdir()
    (project / "data").mkdir()
    (project / "data" / "desktop_settings.json").write_text(
        '{"shortcuts_installed":true,"hotkey":""}', encoding="utf-8",
    )
    data = project / "data" / "library"
    data.mkdir()
    media = project / "lesson.mp4"
    with av.open(str(media), mode="w") as container:
        stream = container.add_stream("libx264", rate=24)
        stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
        for index in range(72):
            pixels = np.zeros((180, 320, 3), dtype=np.uint8)
            pixels[:] = (253, 228, 76)
            pixels[30:150, 30 + index:150 + index] = (133, 203, 114)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    store = VideoStore(data / "project.db")
    store.create_video("desktop-qa", media.name, str(media), str(project / "audio.wav"), 3000)
    from scripts.prepare_desktop_host import prepare_host
    host = prepare_host(project)
    api_path = project / "api" / "main.py"
    text = api_path.read_text(encoding="utf-8")
    qa_route = '''
    @api.post("/api/desktop-qa-task")
    def desktop_qa_task():
        def operation(update, should_cancel):
            while not should_cancel():
                time.sleep(.05)
            raise ProcessingCancelled("Desktop QA task stopped safely")
        return {"job_id": jobs.submit("desktop_qa", None, operation)}

'''
    text = text.replace("    from classcue.desktop.frontend_host import mount_frontend", qa_route + "    from classcue.desktop.frontend_host import mount_frontend")
    api_path.write_text(text, encoding="utf-8")
    print(json.dumps({"project": str(project), "data": str(data), "host": str(host)}, ensure_ascii=True))


if __name__ == "__main__":
    main_session("desktop-application", main)
