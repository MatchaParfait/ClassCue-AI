"""Build the Windows installer from the exact verified release ZIP.
从已校验的发行 ZIP 生成 Windows 安装器。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.release import verify_package


def setup_name(version: str) -> str:
    return f"ClassCue-AI-{version}-Windows-x64-Setup.exe"


def build_setup(root: Path, package: Path, compiler: Path, messages: Path, output: Path) -> Path:
    inventory = verify_package(root, package)
    output.mkdir(parents=True, exist_ok=True)
    output = output.resolve()
    installer = output / setup_name(inventory["version"])
    if installer.exists():
        raise FileExistsError(installer)
    with TemporaryDirectory(prefix="classcue-setup-", dir=output) as temporary:
        staging = Path(temporary)
        payload = staging / "payload"
        with ZipFile(package) as archive:
            archive.extractall(payload)
        # The ZIP keeps its existing update paths. Setup bundles the entry point
        # so its shortcuts work before the first launch prepares the runtime.
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(payload / "scripts/prepare_desktop_entry.ps1"), "-ProjectRoot", str(payload)],
            check=True,
        )
        script = staging / "windows-setup.iss"
        script.write_text((root / "release/windows-setup.iss").read_text(encoding="utf-8"), encoding="utf-8-sig")
        subprocess.run(
            [str(compiler.resolve()), f'/DAppVersion={inventory["version"]}',
             f"/DPayload={payload}", f"/DOutput={output}", f"/DMessages={messages.resolve(strict=True)}", str(script)],
            check=True,
        )
    if not installer.is_file():
        raise FileNotFoundError(installer)
    return installer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--messages", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build_setup(ROOT, args.package, args.compiler, args.messages, args.output))


if __name__ == "__main__":
    main()
