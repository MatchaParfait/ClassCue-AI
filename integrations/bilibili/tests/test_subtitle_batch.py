import asyncio
import json

import httpx
import pytest

import server
from bili_mcp.service import BrowserService
from test_browser import BV, KEYS

COURSE = "BV1xx411c7mE"


@pytest.fixture
def batch_service(tmp_path):
    calls = []

    def platform(request):
        path = request.url.path
        calls.append((path, dict(request.url.params)))
        if path == "/x/web-interface/view":
            pages = 101 if request.url.params["bvid"] == COURSE else 7
            data = {"title": "合成习题课", "pages": [
                {"page": page, "cid": page, "duration": 100, "part": f"合成考点 {page}"}
                for page in range(1, pages + 1)
            ]}
        elif path == "/x/web-interface/nav":
            data = {"wbi_img": KEYS}
        elif path == "/x/player/wbi/v2":
            page = int(request.url.params["cid"])
            if page == 5:
                return httpx.Response(500)
            if page == 6:
                return httpx.Response(412)
            data = {
                "need_login_subtitle": page == 4,
                "subtitle": {"subtitles": [{"lan": "ai-zh", "subtitle_url":
                                           f"//aisubtitle.hdslb.com/{page}.json"}] if page <= 2 else []},
            }
        elif path == "/1.json":
            return httpx.Response(200, json={"body": [
                {"from": start, "to": start + .9, "content": text}
                for start, text in [(0, "先看题目"), (1, "属性的 Ｂ包"), (2, "接下来算闭"),
                                    (3, " 包"), (4, "最后写答案"), (10, "闭"), (30, "包")]
            ]})
        elif path == "/2.json":
            return httpx.Response(200, json={"body": [
                {"from": 5, "to": 6, "content": "这是抽读前的内容"},
                {"from": 10, "to": 11, "content": "这是指定位置的原文"},
            ]})
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"code": 0, "data": data})

    service = BrowserService(tmp_path, transport=httpx.MockTransport(platform))
    service.store.before_request = lambda: None
    return service, calls


def test_parts_batch_projects_pages_and_reports_catalog_limit(batch_service):
    service, calls = batch_service
    result = service.video_parts_batch([COURSE, f"https://www.bilibili.com/video/{COURSE}/?p=2", BV],
                                       start_page=98, limit=2)
    course, other = result["results"]
    assert course["status"] == "available"
    assert course["page_count"] == 101 and not course["pages_complete"]
    assert course["next_start_page"] == 100
    assert course["pages"] == [
        {"page": page, "part": f"合成考点 {page}", "duration_ms": 100000,
         "url": f"https://www.bilibili.com/video/{COURSE}/?p={page}"} for page in (98, 99)
    ]
    assert other["pages"] == [] and other["pages_complete"]
    assert [params["bvid"] for _, params in calls] == [COURSE, BV]


def test_subtitle_batch_calls_mcp_with_variants_real_times_and_partial_results(batch_service, monkeypatch):
    service, calls = batch_service
    monkeypatch.setattr(server, "_service", service)
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    assert tools["get_video_parts_batch"].annotations.readOnlyHint
    assert tools["search_subtitles_batch"].annotations.readOnlyHint
    content = asyncio.run(server.mcp.call_tool("search_subtitles_batch", {
        "targets": [BV, {"video": BV, "page": 2, "sample_start_seconds": 9},
                    *[f"https://www.bilibili.com/video/{BV}/?p={page}" for page in range(3, 8)], COURSE],
        "term_groups": {"闭包": ["闭包", "B包"], "函数依赖": ["函数依赖"]},
        "context_lines": 1,
    }))
    result = json.loads(content[0].text)
    rows = result["results"]
    assert [row["status"] for row in rows] == [
        "matched", "no_match", "no_subtitles", "requires_login", "read_failed",
        "not_checked", "not_checked", "not_checked",
    ]
    assert result["stopped_reason"]["code"] == "platform_paused"
    assert rows[0]["automatic"] and rows[0]["groups"]["函数依赖"]["status"] == "no_match"
    group = rows[0]["groups"]["闭包"]
    assert group["hit_count"] == 2  # Never bridge the 19 second gap.
    alias, split = group["hits"]
    assert alias["matched_terms"] == ["B包"] and not alias["cross_line"]
    assert split["cross_line"] and split["matched_terms"] == ["闭包"]
    assert (split["start_ms"], split["end_ms"]) == (2000, 3900)
    assert split["url"].endswith("p=1&t=2")
    assert [line["text"] for line in split["match"]] == ["接下来算闭", "包"]
    assert split["before"][0]["text"] == "属性的 Ｂ包"
    assert split["after"][0]["text"] == "最后写答案"
    assert [line["text"] for line in rows[1]["sample"]["segments"]] == ["这是指定位置的原文"]
    assert rows[1]["sample"]["url"].endswith("p=2&t=9")
    assert sum(path == "/x/web-interface/view" for path, _ in calls) == 1
    assert [params["cid"] for path, params in calls if path == "/x/player/wbi/v2"] == list("123456")


def test_subtitle_batch_distinguishes_capped_matches_and_unavailable_page(batch_service):
    service, calls = batch_service
    result = service.search_subtitles_batch(
        [{"video": COURSE, "page": 101}, COURSE], {"闭包": ["闭包", "B包"]},
        max_hits_per_group=1,
    )
    unavailable, match = result["results"]
    assert unavailable["status"] == "not_checked" and unavailable["error_code"] == "page_unavailable"
    assert match["groups"]["闭包"]["hit_count"] == 2
    assert match["groups"]["闭包"]["hits_truncated"]
    assert len(match["groups"]["闭包"]["hits"]) == 1
    assert [params["cid"] for path, params in calls if path.endswith("/v2")] == ["1"]
