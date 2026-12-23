"""Build a self-contained Windows uninstall EXE using its own locked dependencies."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = "scripts/Uninstall.exe"


def managed_reference(work, catalog, source, *, uv=None):
    """Build an offline inventory from a fresh copy of the *same* upstream interpreter
    that the desktop requests. Everything (including uv's cache) lives in this build."""
    uv=uv or shutil.which("uv")
    if not uv:
        raise RuntimeError("uv is required to build the Windows managed-Python inventory")
    store, venv = work/"python", work/"venv"
    work.mkdir(exist_ok=False)
    env={k:v for k,v in os.environ.items() if not k.startswith("UV_")}
    env.update(UV_CACHE_DIR=str(work/"cache"), UV_PYTHON_INSTALL_DIR=str(store),
               UV_PYTHON_BIN_DIR=str(work/"bin"), UV_NO_CONFIG="1")
    subprocess.run([uv, "python", "install", "3.12", "--no-bin", "--no-registry",
                    "--install-dir", str(store)], check=True, env=env, cwd=work, timeout=240)
    distributions=[p for p in store.glob("cpython-3.12*-windows-x86_64-*") if p.is_dir()
                   and not p.is_junction() and not p.is_symlink() and (p/"python.exe").is_file()]
    if len(distributions)!=1:
        raise RuntimeError("Expected one clean x64 managed CPython 3.12 distribution")
    dist=distributions[0]
    # `uv sync` renders the signed project's name into its activation scripts;
    # `uv venv` without this argument would catalog a different, empty prompt.
    project_name=tomllib.loads((source/"pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
    subprocess.run([uv, "venv", "--offline", "--no-project", "--prompt", project_name,
                    "--managed-python", "--python", "3.12", str(venv)],
                   cwd=work, env=env, check=True, timeout=90)
    subprocess.run([sys.executable, "-c",
                    "from pathlib import Path;import sys;from classcue.desktop.bootstrap_provenance "
                    "import write_reference;write_reference(Path(sys.argv[1]),Path(sys.argv[2]),"
                    "store=Path(sys.argv[3]),venv=Path(sys.argv[4]))",
                    str(dist), str(catalog), str(store), str(venv)], cwd=source, check=True, timeout=180)
    return dist


def build(root, output, *, preview_key=None):
    if os.name != "nt" or sys.maxsize < 2**32 or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build the x64 uninstall EXE with Python 3.12 on Windows")
    root, output = Path(root).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / "Uninstall.exe"
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(prefix="classcue-uninstall-build-") as folder:
        temp = Path(folder)
        source = temp / "src"
        shutil.copytree(root / "classcue", source / "classcue", ignore=shutil.ignore_patterns("__pycache__"))
        if preview_key is not None:
            if len(base64.b64decode(preview_key, validate=True)) != 32:
                raise ValueError("Expected an isolated preview public key")
            planner = source / "classcue/desktop/uninstall.py"
            code = planner.read_text(encoding="utf-8")
            code, changed = re.subn(r'^OFFICIAL_KEY = "[^"]+"$', f'OFFICIAL_KEY = "{preview_key}"', code, flags=re.M)
            if changed != 1:
                raise RuntimeError("No unique trust anchor to bind the preview")
            planner.write_text(code, encoding="utf-8")
        entry = source / "uninstall_exe.py"
        shutil.copyfile(root / "scripts/uninstall_exe.py", entry)
        environment = temp / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True, timeout=120)
        python = environment / "Scripts/python.exe"
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                        "--require-hashes", "--only-binary=:all:", "-r", str(root/"release/uninstaller-build.lock")],
                       check=True, cwd=temp, timeout=180)
        catalog = temp / "bootstrap-cpython-inventory.json"
        managed_reference(temp/"managed-reference", catalog, root, uv=environment/"Scripts/uv.exe")
        # The binary contains only the offline planner and its small dependency
        # closure, never the site's regular ML, Electron-like host or caches.
        subprocess.run([str(python), "-m", "PyInstaller", "--clean", "--noconfirm", "--onefile", "--windowed",
                        "--noupx", "--name", "Uninstall", "--paths", str(source),
                        "--add-data", str(catalog)+":.",
                        "--distpath", str(temp/"dist"), "--workpath", str(temp/"work"),
                        "--specpath", str(temp), "--icon", str(root/"assets/desktop.ico"),
                        "--add-data", str(root/"scripts/uninstall_options.ps1")+":.", str(entry)],
                       check=True, cwd=temp, timeout=240)
        artifact = temp / "dist/Uninstall.exe"
        with artifact.open("rb") as incoming, target.open("xb") as out:
            shutil.copyfileobj(incoming, out)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--preview-key", action="store_true",
                        help="Freeze the disposable key in this preview checkout, never a production key substitution")
    args = parser.parse_args()
    key = json.loads((ROOT/"release_config.json").read_bytes())["public_key"] if args.preview_key else None
    print(build(ROOT, args.output, preview_key=key))
