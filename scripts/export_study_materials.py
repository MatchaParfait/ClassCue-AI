"""Export the retired study material library to a local ZIP.
将已退役的学习资料库导出为本机 ZIP。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

from classcue.study_material_library.archive import export_archive


def main() -> int:
    parser = argparse.ArgumentParser(description="只读导出历史学习资料、原件、附件和题目选区。")
    parser.add_argument("output", type=Path, metavar="输出.zip")
    parser.add_argument("--database", type=Path, help="备份库的 project.db")
    parser.add_argument("--materials-root", type=Path, help="备份库的 study-materials 目录")
    args = parser.parse_args()

    try:
        if args.database is None:
            from classcue.paths import PROJECT_ROOT
            from classcue.storage.app_storage import load_data_root
            from classcue.storage.directories import library_scope

            database = load_data_root() / "project.db"
            materials_root = args.materials_root or Path(library_scope(PROJECT_ROOT, database)) / "study-materials"
        else:
            database = args.database.expanduser().resolve()
            materials_root = args.materials_root or database.parent / "study-materials"
        result = export_archive(database, materials_root, args.output)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"学习资料导出失败。{error}", file=sys.stderr)
        return 1
    print(f"已导出 {result['documents']} 份资料、{result['questions']} 道题目和 {result['resources']} 个文件。")
    if result["issues"]:
        print(f"有 {result['issues']} 项导出问题，详见压缩包内 index.json 的 issues。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
