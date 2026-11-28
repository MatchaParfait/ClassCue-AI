"""Bounded browsing operations shared by MCP tools and offline tests."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bili_mcp.client import BilibiliAccount, BilibiliClient, BilibiliError, video_url
from bili_mcp.login import BilibiliQrLogin
from bili_mcp.store import BilibiliStore, MAX_REQUESTS_PER_HOUR
from bili_mcp.filters import VideoFilters
from bili_mcp.subtitle_search import MAX_TARGETS, prepare_groups, search_part

BV = re.compile(r"BV[0-9A-Za-z]{10}")
BATCH_SECONDS = 30
BATCH_STOP_ERRORS = {"platform_paused", "budget_exceeded", "rate_limited", "batch_timeout"}


def validate_scan(page: int, max_pages: int) -> None:
    if type(page) is not int or type(max_pages) is not int or not 1 <= page <= 5 or not 1 <= max_pages <= 5:
        raise ValueError("page 和 max_pages 必须在 1 到 5 之间")


def video_reference(video: str, page: int | None = None) -> tuple[str, int]:
    value = video.strip()
    if BV.fullmatch(value):
        bvid, query_page = value, 1
    else:
        try:
            parsed = urlsplit(value)
            match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10})/?", parsed.path)
            if (parsed.scheme != "https" or parsed.hostname not in
                    {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
                    or parsed.username or parsed.password or parsed.port not in {None, 443}
                    or not match):
                raise ValueError
            bvid = match[1]
            values = parse_qs(parsed.query, max_num_fields=32)
            pages = values.get("p", ["1"])
            if len(pages) != 1:
                raise ValueError
            query_page = int(pages[0])
        except ValueError:
            raise ValueError("请输入 BV 号或 HTTPS B 站视频长链接；短链接请先在浏览器展开") from None
    selected = query_page if page is None else page
    if type(selected) is not int or not 1 <= selected <= 10000:
        raise ValueError("分 P 编号应在 1 到 10000 之间")
    return bvid, selected


class BrowserService:
    def __init__(self, directory: Path, *, transport=None):
        self.directory = directory
        self.store = BilibiliStore(directory)
        self.account = BilibiliAccount(directory)
        self.login = BilibiliQrLogin(self.account, transport=transport)
        self.transport = transport

    def client(self) -> BilibiliClient:
        client = BilibiliClient(self.store, self.account.load(), transport=self.transport)
        client.before_request = self.store.before_request
        return client

    def status(self) -> dict:
        return {
            "configured": self.account.path.is_file(),
            "pause": self.store.control("platform_pause"),
            "request_budget": self.store.control("request_budget"),
            "max_requests_per_hour": MAX_REQUESTS_PER_HOUR,
            "mode": "public_popular_and_search",
        }

    def _scan(self, load, page: int, max_pages: int, filters: VideoFilters) -> dict:
        validate_scan(page, max_pages)
        pages, matched, seen = [], [], set()
        missing, duplicates = 0, 0
        has_more, last = False, page
        platform_total = None
        for current in range(page, min(6, page + max_pages)):
            result = load(current)
            pages.append(current)
            last = current
            platform_total = result.get("platform_total", platform_total)
            for row in result["videos"]:
                if row["bvid"] in seen:
                    duplicates += 1
                    continue
                seen.add(row["bvid"])
                verdict = filters.match(row)
                missing += verdict == "missing_metrics"
                if verdict == "matched":
                    matched.append(row)
            has_more = bool(result["has_more"])
            if not has_more:
                break
        return {
            "videos": matched, "page": page, "scanned_pages": pages, "scanned_videos": len(seen),
            "matched_count": len(matched), "excluded_missing_metrics": missing,
            "duplicate_videos": duplicates, "filters": filters.as_dict(),
            "has_more": has_more, "next_page": last + 1 if has_more and last < 5 else None,
            "scan_limit_reached": has_more, "platform_total_before_local_filters": platform_total,
            "coverage": "scanned_pages_only",
        }

    def search(self, keyword: str, page: int = 1, order: str = "totalrank",
               min_duration_seconds: int | None = None, max_duration_seconds: int | None = None,
               min_views: int | None = None, max_views: int | None = None,
               max_pages: int = 1, duration_bucket: int = 0) -> dict:
        keyword = keyword.strip()
        if not 1 <= len(keyword) <= 100:
            raise ValueError("搜索词应为 1 到 100 个字符")
        if not 1 <= page <= 5:
            raise ValueError("单次搜索仅支持前五页")
        if order not in {"totalrank", "click", "pubdate", "dm", "stow"}:
            raise ValueError("不支持的排序方式")
        if type(duration_bucket) is not int or not 0 <= duration_bucket <= 4:
            raise ValueError("原生时长档位 duration_bucket 必须在 0 到 4 之间")
        filters = VideoFilters(min_duration_seconds, max_duration_seconds, min_views, max_views)
        with self.client() as client:
            result = self._scan(lambda current: client.search(keyword, current, order, duration_bucket),
                                page, max_pages, filters)
        return {**result, "keyword": keyword, "order": order, "source": "bilibili_search",
                "native_duration_bucket": duration_bucket}

    def popular(self, page: int = 1, min_duration_seconds: int | None = None,
                max_duration_seconds: int | None = None, min_views: int | None = None,
                max_views: int | None = None, max_pages: int = 1) -> dict:
        filters = VideoFilters(min_duration_seconds, max_duration_seconds, min_views, max_views)
        with self.client() as client:
            return {**self._scan(client.popular, page, max_pages, filters),
                    "source": "bilibili_public_popular"}

    def regions(self, include_subregions: bool = False) -> dict:
        with self.client() as client:
            result = client.regions()
        if not include_subregions:
            for row in result["regions"]:
                row.pop("subregions", None)
        result["browse_scope"] = "top_level_native_video_regions"
        return result

    def browse_region(self, region: str, page: int = 1, min_duration_seconds: int | None = None,
                      max_duration_seconds: int | None = None, min_views: int | None = None,
                      max_views: int | None = None, max_pages: int = 1) -> dict:
        name = region.strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("请提供原生分区名称、route 或编号")
        validate_scan(page, max_pages)
        filters = VideoFilters(min_duration_seconds, max_duration_seconds, min_views, max_views)
        with self.client() as client:
            catalog = client.regions()
            selected = next((row for row in catalog["regions"] if name in {
                row["name"], row["route"], str(row["id"]) if row["id"] else "",
            }), None)
            if selected is None:
                raise ValueError("未找到当前原生主分区，请先用 list_regions 查看名称或编号；不要使用旧版搜索分区编号")
            if not selected["feed_supported"]:
                raise ValueError("该入口不提供普通视频分区推荐，请选择 list_regions 中 feed_supported=true 的主分区")
            result = self._scan(lambda current: client.region_feed(selected["id"], current),
                                page, max_pages, filters)
        return {**result, "source": "bilibili_native_region_feed",
                "region": {key: selected[key] for key in ("id", "name", "route", "url")},
                "config_version": catalog["config_version"]}

    def details(self, video: str) -> dict:
        bvid, _ = video_reference(video)
        with self.client() as client:
            return client.metadata(bvid)

    @staticmethod
    def _batch_size(values: list) -> None:
        if not 1 <= len(values) <= MAX_TARGETS:
            raise ValueError(f"每批请传入 1 到 {MAX_TARGETS} 项，按优先顺序排列")

    def _read_batch(self, rows: list[dict], read) -> dict:
        deadline = time.monotonic() + BATCH_SECONDS

        def check_deadline():
            if time.monotonic() >= deadline:
                raise BilibiliError("batch_timeout", "已达到本批读取时间上限")

        def reserve_request():
            check_deadline()
            self.store.before_request()

        try:
            client = self.client()
        except BilibiliError as error:
            for row in rows:
                row.update(status="not_checked", error_code=error.code)
            return {"results": rows, "stopped_reason": {"code": error.code, "message": str(error)}}

        stopped = None
        with client:
            client.before_request = reserve_request
            for row in rows:
                if stopped:
                    row.update(status="not_checked", error_code=stopped["code"])
                    continue
                try:
                    check_deadline()
                    row.update(read(client, row))
                except BilibiliError as error:
                    if error.code in BATCH_STOP_ERRORS:
                        stopped = {"code": error.code, "message": str(error)}
                        row.update(status="not_checked", error_code=error.code)
                    else:
                        row.update(status="read_failed", error_code=error.code, error_message=str(error))
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    row.update(status="read_failed", error_code="invalid_response")
        return {"results": rows, "stopped_reason": stopped}

    def video_parts_batch(self, videos: list[str], start_page: int = 1, limit: int = 30) -> dict:
        self._batch_size(videos)
        if not 1 <= start_page <= 100 or not 1 <= limit <= 100:
            raise ValueError("start_page 和 limit 必须在 1 到 100 之间")
        bvids = dict.fromkeys(video_reference(video)[0] for video in videos)
        rows = [{"bvid": bvid, "url": video_url(bvid)} for bvid in bvids]

        def read(client, row):
            metadata = client.metadata(row["bvid"])
            pages = metadata["pages"]
            end_page = start_page + limit
            return {
                "status": "available", "title": metadata["title"],
                "page_count": metadata["page_count"], "pages_complete": metadata["pages_complete"],
                "pages": [{key: part[key] for key in ("page", "part", "duration_ms", "url")}
                          for part in pages if start_page <= part["page"] < end_page],
                "next_start_page": end_page if any(part["page"] >= end_page for part in pages) else None,
            }

        return {**self._read_batch(rows, read), "start_page": start_page, "limit": limit,
                "evidence": "metadata_only"}

    def search_subtitles_batch(self, targets: list[str | dict], term_groups: dict[str, list[str]],
                               context_lines: int = 2, max_hits_per_group: int = 3) -> dict:
        self._batch_size(targets)
        if not 0 <= context_lines <= 4 or not 1 <= max_hits_per_group <= 5:
            raise ValueError("context_lines 须在 0 到 4 之间，max_hits_per_group 须在 1 到 5 之间")
        groups = prepare_groups(term_groups)
        rows = []
        for target in targets:
            options = {"video": target} if isinstance(target, str) else target
            bvid, page = video_reference(options["video"], options.get("page"))
            sample_start = options.get("sample_start_seconds")
            if sample_start is not None and not 0 <= sample_start <= 604800:
                raise ValueError("sample_start_seconds 须在 0 到 604800 之间")
            rows.append({"bvid": bvid, "page": page, "url": video_url(bvid, page),
                         "sample_start_seconds": sample_start})

        def read(client, row):
            bvid, page = row["bvid"], row["page"]
            metadata = client.metadata(bvid)
            row["title"] = metadata["title"]
            unit = next((part for part in metadata["pages"] if part["page"] == page), None)
            if unit is None:
                return {"status": "not_checked", "error_code": "page_unavailable",
                        "page_count": metadata["page_count"], "pages_complete": metadata["pages_complete"]}
            row.update(part=unit["part"], duration_ms=unit["duration_ms"])
            track = client.subtitles(unit)
            segments = track["segments"]
            info = {key: track[key] for key in ("status", "language", "track_id", "automatic") if key in track}
            info["total_segments"] = len(segments)
            if track["status"] == "available":
                info.update(search_part(bvid, page, segments, groups, context_lines,
                                        max_hits_per_group, row["sample_start_seconds"]))
            return info

        return {**self._read_batch(rows, read), "term_groups": term_groups, "evidence": "subtitles_only"}

    def subtitles(self, video: str, page: int | None = None, offset: int = 0,
                  limit: int = 80, keyword: str = "", start_seconds: int = 0,
                  end_seconds: int | None = None) -> dict:
        bvid, selected = video_reference(video, page)
        if offset < 0 or not 1 <= limit <= 200 or len(keyword) > 100 or start_seconds < 0:
            raise ValueError("字幕参数无效：offset/start_seconds 非负，limit 在 1 到 200 之间")
        if end_seconds is not None and end_seconds <= start_seconds:
            raise ValueError("字幕结束时间必须晚于开始时间")
        with self.client() as client:
            metadata = client.metadata(bvid)
            unit = next((item for item in metadata["pages"] if item["page"] == selected), None)
            if unit is None:
                raise ValueError("分 P 不存在或超过前 100 个分 P 的目录读取范围")
            result = client.subtitles(unit)
        segments = result.pop("segments")
        start_ms = start_seconds * 1000
        end_ms = end_seconds * 1000 if end_seconds is not None else None
        eligible = [item for item in segments if item["end_ms"] > start_ms
                    and (end_ms is None or item["start_ms"] < end_ms)]
        keyword = keyword.strip().casefold()
        if keyword:
            hits = [index for index, item in enumerate(eligible) if keyword in item["text"].casefold()]
            indices = {index for hit in hits for index in range(max(0, hit - 3), min(len(eligible), hit + 4))}
            eligible = [item for index, item in enumerate(eligible) if index in indices]
        selected_rows, size = [], 0
        for row in eligible[offset:offset + limit]:
            if selected_rows and size + len(row["text"]) > 20000:
                break
            selected_rows.append({**row, "url": video_url(bvid, selected, row["start_ms"])})
            size += len(row["text"])
        next_offset = offset + len(selected_rows)
        return {
            **result, "bvid": bvid, "page": selected, "title": metadata["title"],
            "part": unit["part"], "url": unit["url"],
            "start_seconds": start_seconds, "end_seconds": end_seconds,
            "total_segments": len(segments), "matching_segments": len(eligible),
            "offset": offset, "next_offset": next_offset if next_offset < len(eligible) else None,
            "segments": selected_rows, "evidence": "subtitles_only",
        }

    def open_video(self, video: str, page: int | None = None, seconds: int = 0) -> dict:
        bvid, selected = video_reference(video, page)
        if not 0 <= seconds <= 604800:
            raise ValueError("播放时间应在 0 到 604800 秒之间")
        url = video_url(bvid, selected, seconds * 1000)
        if os.name != "nt":
            raise BilibiliError("unsupported_platform", "当前浏览器打开功能仅支持 Windows")
        os.startfile(url)
        return {"opened": True, "url": url}

    def logout(self) -> dict:
        self.login.cancel()
        self.account.delete()
        return self.status()

    def resume(self, acknowledge_account_risk: bool) -> dict:
        if acknowledge_account_risk is not True:
            raise ValueError("请先检查账号和平台提示，再明确确认恢复读取")
        self.store.set_control("platform_pause", None)
        return self.status()
