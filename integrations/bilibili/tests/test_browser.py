from __future__ import annotations

import time

import httpx
import pytest

from bili_mcp.client import BilibiliAccount, BilibiliClient, BilibiliError, wbi_sign
from bili_mcp.service import BrowserService, video_reference
from bili_mcp.store import BilibiliStore

BV = "BV1xx411c7mD"
KEYS = {
    "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
    "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
}


class Network:
    def __init__(self):
        self.calls = []
        self.needs_login = False

    def __call__(self, request):
        self.calls.append(request)
        path = request.url.path
        if request.url.host == "aisubtitle.hdslb.com":
            assert not request.headers.get("cookie")
            return httpx.Response(200, json={"body": [
                {"from": index, "to": index + .9, "content": f"synthetic text {index}"}
                for index in range(20)
            ]})
        if path.endswith("/nav"):
            code = 0 if request.headers.get("cookie") else -101
            return httpx.Response(200, json={"code": code, "data": {"wbi_img": KEYS}})
        if path.endswith("/view"):
            data = {
                "title": "Synthetic video", "desc": "Synthetic description",
                "owner": {"name": "Synthetic author"},
                "pages": [{"page": page, "cid": 100 + page, "duration": 30, "part": f"Part {page}"}
                          for page in (1, 2)],
            }
        elif path.endswith("/type"):
            assert request.url.params["page"] == "2"
            assert request.url.params["order"] == "pubdate"
            assert request.url.params["w_rid"]
            data = {"result": [{"bvid": BV, "title": '<em class="keyword">Synthetic</em>'}]}
        elif path.endswith("/popular"):
            data = {"list": [{"bvid": BV, "title": "Synthetic popular"}], "no_more": True}
        elif path.endswith("/v2"):
            assert request.url.params["cid"] == "102"
            data = {"subtitle": {
                "need_login_subtitle": self.needs_login,
                "subtitles": [] if self.needs_login else [
                    {"lan": "zh-CN", "subtitle_url": "//aisubtitle.hdslb.com/sample.json"},
                ],
            }}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"code": 0, "data": data})


@pytest.fixture
def browser(tmp_path):
    network = Network()
    service = BrowserService(tmp_path, transport=httpx.MockTransport(network))
    service.store.before_request = lambda: None
    return service, network


def test_search_uses_signed_pagination_and_strips_highlight_html(browser):
    service, network = browser
    result = service.search("synthetic", 2, "pubdate")
    assert result["videos"][0]["title"] == "Synthetic"
    assert len(network.calls) == 2
    service.search("synthetic", 2, "pubdate")
    assert len(network.calls) == 2


def test_popular_is_distinct_from_personal_recommendations(browser):
    service, _ = browser
    result = service.popular()
    assert result["videos"][0]["bvid"] == BV
    assert result["next_page"] is None
    assert service.status()["mode"] == "public_popular_and_search"


def test_subtitles_use_url_page_and_real_timestamps_with_stable_pagination(browser):
    service, _ = browser
    result = service.subtitles(f"https://www.bilibili.com/video/{BV}/?p=2", limit=3)
    assert result["page"] == 2
    assert result["evidence"] == "subtitles_only"
    assert result["total_segments"] == 20
    assert result["next_offset"] == 3
    following = service.subtitles(BV, page=2, offset=3, limit=3)
    assert [row["id"] for row in following["segments"]] == [4, 5, 6]
    assert following["segments"][0]["url"].endswith("p=2&t=3")
    filtered = service.subtitles(BV, page=2, keyword="text 10", start_seconds=8)
    assert [row["id"] for row in filtered["segments"]] == list(range(9, 15))


def test_subtitle_window_preserves_contiguous_rows_and_pagination(browser):
    service, network = browser
    with pytest.raises(ValueError, match="结束时间"):
        service.subtitles(BV, page=2, start_seconds=7, end_seconds=7)
    assert not network.calls
    result = service.subtitles(BV, page=2, start_seconds=7, end_seconds=11, limit=2)
    assert result["matching_segments"] == 4
    assert result["next_offset"] == 2
    assert [(row["id"], row["start_ms"]) for row in result["segments"]] == [(8, 7000), (9, 8000)]
    following = service.subtitles(BV, page=2, start_seconds=7, end_seconds=11, offset=2)
    assert [row["id"] for row in following["segments"]] == [10, 11]
    assert following["segments"][0]["url"].endswith("p=2&t=9")
    assert following["next_offset"] is None


def test_subtitle_absence_requires_login_and_does_not_invent_content(browser):
    service, network = browser
    network.needs_login = True
    result = service.subtitles(BV, page=2)
    assert result["status"] == "requires_login"
    assert result["segments"] == []
    assert result["next_offset"] is None


@pytest.mark.parametrize("video", [
    "https://www.bilibili.com.evil.example/video/" + BV,
    "https://evil.example/video/" + BV,
    "file:///video/" + BV,
    "https://user@www.bilibili.com/video/" + BV,
    "https://www.bilibili.com:444/video/" + BV,
    "https://www.bilibili.com/video/" + BV + "?p=1&p=2",
    "https://www.bilibili.com/video/" + BV + "?p=-1",
    "https://b23.tv/short",
])
def test_video_reference_rejects_untrusted_urls(video):
    with pytest.raises(ValueError):
        video_reference(video)


def test_browser_open_is_restricted_and_preserves_position(browser, monkeypatch):
    service, network = browser
    opened = []
    monkeypatch.setattr("bili_mcp.service.os.startfile", opened.append)
    result = service.open_video(BV, 2, 12)
    assert opened == [result["url"]]
    assert opened[0].endswith("p=2&t=12")
    assert network.calls == []


def test_pause_survives_restart_blocks_cached_content_and_requires_acknowledgment(browser):
    service, network = browser
    service.popular()
    service.store.set_control("platform_pause", {"reason": "http_412"})
    calls = len(network.calls)
    with pytest.raises(BilibiliError, match="暂停"):
        service.popular()
    assert len(network.calls) == calls
    second = BrowserService(service.directory)
    assert second.status()["pause"]["reason"] == "http_412"
    with pytest.raises(ValueError):
        second.resume(False)
    assert second.resume(True)["pause"] is None


def test_hourly_budget_persists_across_instances(tmp_path):
    first = BilibiliStore(tmp_path)
    first.set_control("request_budget", {"started": time.time(), "count": 120})
    second = BilibiliStore(tmp_path)
    with pytest.raises(BilibiliError, match="120"):
        second.before_request()


def test_database_handles_are_released_after_cache_and_control_operations(tmp_path):
    store = BilibiliStore(tmp_path)
    store.set_control("example", {"value": 1})
    store.cache_put("example", {"value": 2})
    assert store.control("example") == {"value": 1}
    assert store.cache_get("example") == {"value": 2}
    store.path.unlink()
    assert not store.path.exists()


def test_risk_response_persists_pause_and_does_not_retry(tmp_path):
    store = BilibiliStore(tmp_path)
    calls = []

    def fail(request):
        calls.append(request)
        return httpx.Response(412)

    with BilibiliClient(store, transport=httpx.MockTransport(fail)) as client:
        for _ in range(2):
            with pytest.raises(BilibiliError):
                client.metadata(BV)
    assert len(calls) == 1
    assert BilibiliStore(tmp_path).control("platform_pause")["reason"] == "http_412"


def test_cookie_is_only_sent_to_api_and_cache_is_account_scoped(tmp_path):
    store, network = BilibiliStore(tmp_path), Network()
    for cookie in ("SESSDATA=synthetic-session", ""):
        with BilibiliClient(store, cookie, transport=httpx.MockTransport(network)) as client:
            unit = client.metadata(BV)["pages"][1]
            client.subtitles(unit)
    assert len(network.calls) == 8
    assert "synthetic-session" in network.calls[0].headers["cookie"]
    assert not network.calls[4].headers.get("cookie")


@pytest.mark.parametrize("url", [
    "https://evil.example/example.json",
    "https://aisubtitle.hdslb.com.evil.example/example.json",
    "http://aisubtitle.hdslb.com/example.json",
])
def test_subtitle_fetch_rejects_other_hosts(tmp_path, url):
    with BilibiliClient(BilibiliStore(tmp_path)) as client:
        with pytest.raises(BilibiliError, match="未经允许"):
            client.get(url, subtitle=True)


def test_dpapi_round_trip_never_writes_cleartext(tmp_path):
    account = BilibiliAccount(tmp_path)
    cookie = "SESSDATA=synthetic-private-session"
    account.save(cookie)
    assert cookie.encode() not in account.path.read_bytes()
    assert account.load() == cookie
    account.delete()
    assert account.load() == ""


def test_wbi_protocol_vector():
    result = wbi_sign({"foo": "114", "bar": "514", "baz": 1919810},
                      KEYS["img_url"], KEYS["sub_url"], 1702204169)
    assert result["w_rid"] == "6149fdadf571698ca7e6a567265cd0ee"
