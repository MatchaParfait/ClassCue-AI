"""Scope and page registered video identities. No file opens or media probes here."""

from __future__ import annotations

from classcue.desktop import bundle_format as fmt
from classcue.device_exchange.share import ShareError

TREE = """WITH RECURSIVE tree(id) AS (
    SELECT id FROM video_folders WHERE id = ?
    UNION SELECT f.id FROM video_folders f JOIN tree ON f.parent_id = tree.id
) """
PAGE_SIZE = 50
VALID_HASH = "(typeof(v.content_hash) = 'text' AND length(v.content_hash) = 64 AND v.content_hash NOT GLOB '*[^0-9a-f]*')"


def group_labels(folders, current, root):
    group, seen = [], set()
    while current != root:
        if current in seen or current not in folders:
            raise ShareError("视频库文件夹结构已改变，请重新打开", 409)
        seen.add(current)
        group.append(fmt.label(folders[current]["name"]))
        current = folders[current]["parent_id"]
    group.reverse()
    return tuple(group if len(group) <= 32 else ["…", *group[-31:]])


def _labels_for_page(conn, rows, folder_id):
    ids = sorted({r["library_folder_id"] for r in rows})
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    # Read only ancestors needed to label this bounded page, stopping at the selected folder.
    sql = f"""WITH RECURSIVE ancestors(id, parent_id, name) AS (
        SELECT id, parent_id, name FROM video_folders WHERE id IN ({marks})
        UNION SELECT f.id, f.parent_id, f.name FROM video_folders f
        JOIN ancestors a ON a.parent_id = f.id WHERE a.id != ?
    ) SELECT * FROM ancestors"""
    folders = {r["id"]: r for r in conn.execute(sql, (*ids, folder_id))}
    return [{"video_id": v["id"], "name": fmt.label(v["display_name"] or v["filename"]),
             "group": group_labels(folders, v["library_folder_id"], folder_id)} for v in rows]


def pages(store, folder_id, known_hashes: frozenset[str], offsets: dict[str, int]):
    """Compare registered hashes only; unknown package rows never contribute a guessed identity."""
    with store.connect() as conn:
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM video_folders WHERE id = ?", (folder_id,)).fetchone():
            raise ShareError("所选接收文件夹不存在，请重新打开", 404)
        result = {}
        for kind, offset in offsets.items():
            args = [folder_id]
            if kind == "invalid_registration":
                where = "NOT " + VALID_HASH
            elif kind == "unpaired":
                where = VALID_HASH
                if known_hashes:
                    where += " AND v.content_hash NOT IN (" + ",".join("?" for _ in known_hashes) + ")"
                    args.extend(sorted(known_hashes))
            else:
                raise ShareError("未知的接收端目录清单")
            source = " FROM videos v WHERE v.is_secondary = 0 AND v.library_folder_id IN (SELECT id FROM tree) AND " + where
            total = conn.execute(TREE + "SELECT count(*)" + source, args).fetchone()[0]
            rows = conn.execute(TREE + "SELECT v.id, v.display_name, v.filename, v.library_folder_id" +
                                source + " ORDER BY v.id LIMIT ? OFFSET ?", (*args, PAGE_SIZE, offset)).fetchall()
            result[kind] = {"total": total, "offset": offset, "page_size": PAGE_SIZE,
                            "items": _labels_for_page(conn, rows, folder_id)}
        return result
