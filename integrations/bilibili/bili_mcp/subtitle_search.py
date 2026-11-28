"""Find literal term variants in adjacent subtitle lines and return timed excerpts.
在相邻字幕句中查找字面变体，并返回带时间的原文片段。
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from unicodedata import normalize

from bili_mcp.client import video_url

MAX_TARGETS = 8
MAX_GROUPS = 8
MAX_TERMS = 12
MAX_TERM_LENGTH = 100
MAX_MATCH_LINES = 3
MAX_GAP_MS = 2000
MAX_EXCERPT_CHARS = 1600  # Per part, shared by hit context and the optional sample.


def normalized(text: str) -> str:
    return "".join(normalize("NFKC", text).casefold().split())


def prepare_groups(term_groups: dict[str, list[str]]) -> dict[str, dict[str, str]]:
    if not 1 <= len(term_groups) <= MAX_GROUPS:
        raise ValueError(f"请传入 1 到 {MAX_GROUPS} 个考点分组")
    groups = {}
    for label, terms in term_groups.items():
        if not label.strip() or len(label) > MAX_TERM_LENGTH or not 1 <= len(terms) <= MAX_TERMS:
            raise ValueError(f"考点名称须为 1 到 {MAX_TERM_LENGTH} 个字符，每组须有 1 到 {MAX_TERMS} 个词")
        variants: dict[str, str] = {}
        for term in terms:
            key = normalized(term)
            if not key or len(term) > MAX_TERM_LENGTH:
                raise ValueError(f"每个词须为 1 到 {MAX_TERM_LENGTH} 个字符")
            variants.setdefault(key, term.strip())
        groups[label] = variants
    return groups


def find_matches(segments: list[dict], terms: set[str]):
    lines = [normalized(row["text"]) for row in segments]
    for first, line in enumerate(lines):
        if not line:
            continue
        window = line
        starts = [0]
        for last in range(first + 1, min(first + MAX_MATCH_LINES, len(lines))):
            if segments[last]["start_ms"] - segments[last - 1]["end_ms"] > MAX_GAP_MS:
                break
            starts.append(len(window))
            window += lines[last]
        hits = defaultdict(set)
        for term in terms:
            start = window.find(term)
            while 0 <= start < len(line):
                end_line = bisect_right(starts, start + len(term) - 1) - 1
                hits[first + end_line].add(term)
                if end_line + 1 == len(starts):
                    break
                # Skip later occurrences with the same first and last line.
                start = window.find(term, starts[end_line + 1] - len(term) + 1)
        for last, matched in sorted(hits.items()):
            yield first, last, matched


def search_part(
    bvid: str, page: int, segments: list[dict], groups: dict[str, dict[str, str]],
    context_lines: int, max_hits_per_group: int, sample_start_seconds: int | None,
) -> dict:
    remaining = MAX_EXCERPT_CHARS

    def excerpt(start: int, end: int) -> tuple[list[dict], bool]:
        nonlocal remaining
        rows = []
        for segment in segments[start:end]:
            if len(segment["text"]) > remaining:
                return rows, True
            remaining -= len(segment["text"])
            rows.append({**segment, "url": video_url(bvid, page, segment["start_ms"])})
        return rows, False

    terms = set().union(*(variants.keys() for variants in groups.values()))
    findings = {label: {"hit_count": 0, "hits": []} for label in groups}
    for first, last, matched in find_matches(segments, terms):
        matched_groups = [
            (label, [original for key, original in variants.items() if key in matched])
            for label, variants in groups.items()
        ]
        for label, matched_terms in matched_groups:
            if not matched_terms:
                continue
            group = findings[label]
            group["hit_count"] += 1
            if len(group["hits"]) >= max_hits_per_group:
                continue
            start_ms = segments[first]["start_ms"]
            end_ms = max(row["end_ms"] for row in segments[first:last + 1])
            # Retain hit text before spending the remaining allowance on context.
            match, cut_match = excerpt(first, last + 1)
            before, cut_before = excerpt(max(0, first - context_lines), first)
            after, cut_after = excerpt(last + 1, last + 1 + context_lines)
            group["hits"].append({
                "matched_terms": matched_terms, "start_ms": start_ms, "end_ms": end_ms,
                "url": video_url(bvid, page, start_ms), "cross_line": first != last,
                "before": before, "match": match, "after": after,
                "context_truncated": cut_match or cut_before or cut_after,
            })
    for group in findings.values():
        group["status"] = "matched" if group["hit_count"] else "no_match"
        group["hits_truncated"] = group["hit_count"] > len(group["hits"])

    has_match = any(group["hit_count"] for group in findings.values())
    result = {"status": "matched" if has_match else "no_match", "groups": findings}
    if not has_match and sample_start_seconds is not None:
        start_ms = sample_start_seconds * 1000
        end_ms = start_ms + 30000
        sample = [row for row in segments if row["end_ms"] > start_ms and row["start_ms"] < end_ms]
        rows = []
        for segment in sample[:12]:
            if len(segment["text"]) > remaining:
                break
            remaining -= len(segment["text"])
            rows.append({**segment, "url": video_url(bvid, page, segment["start_ms"])})
        result["sample"] = {
            "start_seconds": sample_start_seconds, "end_seconds": sample_start_seconds + 30,
            "url": video_url(bvid, page, start_ms), "segments": rows,
            "truncated": len(rows) < len(sample),
        }
    return result
