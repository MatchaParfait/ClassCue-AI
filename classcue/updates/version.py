"""The Python project metadata is the release version's single source of truth.
从项目元数据读取应用和发行使用的版本。
"""

from classcue.paths import PROJECT_ROOT

from pathlib import Path
import tomllib


VERSION = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
