import json

import httpx
import pytest

from bili_mcp.client import BilibiliError
from bili_mcp.filters import VideoFilters, duration_seconds, integer_metric
from bili_mcp.service import BrowserService

from test_browser import KEYS


def bv(index):
    return f"BV1xx411c7{index:02d}"


class RegionNetwork:
    def __init__(self):
        self.calls = []
        self.no_more = False
        self.corrupt_config = False

    def __call__(self, request):
        self.calls.append(request)
        path, params = request.url.path, request.url.params
        if path.endswith("/nav"):
            data = {"wbi_img": KEYS}
        elif path.endswith("/namespace/data"):
            assert params["appKey"] == "333.1339" and params["nscode"] == "10"
            ai = {
                "tid": 1011, "route": "ai", "name": "人工智能", "config": {"enableSub": 0},
                "sub": [{"tid": 2096, "route": "tutorial", "name": "AI学习"}],
            }
            data = {"versionId": "synthetic-config-v2", "data": {
                "channel_list.sort": json.dumps(["anime", "ai"]),
                "channel_list.ai": "bad-json" if self.corrupt_config else json.dumps(ai),
                "channel_list.anime": json.dumps({"tid": 0, "route": "anime", "name": "番剧"}),
            }}
        elif path.endswith("/region/feed/rcmd"):
            assert params["from_region"] == "1011"
            assert params["device"] == "web" and params["plat"] == "30" and params["w_rid"]
            if self.no_more:
                return httpx.Response(200, json={"code": 62013, "message": "no more", "data": {}})
            page = int(params["display_id"])
            rows = {
                1: [(0, 600, 100000), (1, 1200, 1000000), (2, 599, 200000), (3, 900, None)],
                2: [(0, 600, 100000), (4, 901, 999999), (5, 1201, 300000), (6, 900, 1000001)],
            }.get(page, [])
            data = {"archives": [
                {"bvid": bv(index), "title": f"Synthetic {index}", "duration": duration,
                 "stat": {"view": views}, "author": {"name": "Synthetic author"}}
                for index, duration, views in rows
            ]}
        elif path.endswith("/search/type"):
            assert params["duration"] == "2"
            page = int(params["page"])
            data = {"numPages": 2, "numResults": 2, "result": [{
                "bvid": bv(page), "title": "Synthetic search", "duration": "15:00",
                "play": "100000" if page == 1 else "12.3万", "typeid": "36",
            }]}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"code": 0, "data": data})


@pytest.fixture
def browser(tmp_path):
    network = RegionNetwork()
    service = BrowserService(tmp_path, transport=httpx.MockTransport(network))
    service.store.before_request = lambda: None
    return service, network


@pytest.mark.parametrize("raw,expected", [
    ("10:00", 600), ("20:00", 1200), ("1:02:03", 3723), (600, 600), ("600", 600),
    ("10:60", None), ("1:60:00", None), ("unknown", None), (True, None), (-1, None),
])
def test_duration_parsing_preserves_exact_seconds(raw, expected):
    assert duration_seconds(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("100000", 100000), (0, 0), (1000000, 1000000), ("12.3万", None),
    ("--", None), (None, None), (True, None), (-1, None),
])
def test_play_counts_are_not_estimated_from_abbreviations(raw, expected):
    assert integer_metric(raw) == expected


def test_native_region_configuration_is_dynamic_and_cached(browser):
    service, network = browser
    catalog = service.regions()
    ai = catalog["regions"][1]
    assert (ai["id"], ai["name"], ai["route"]) == (1011, "人工智能", "ai")
    assert not ai["subregions_visible"] and "subregions" not in ai
    assert not catalog["regions"][0]["feed_supported"]
    full = service.regions(include_subregions=True)
    assert full["regions"][1]["subregions"][0]["id"] == 2096
    assert len(network.calls) == 1


@pytest.mark.parametrize("region", ["ai", "人工智能", "1011"])
def test_native_region_feed_filters_inclusive_ranges_deduplicates_and_reports_scan(browser, region):
    service, _ = browser
    result = service.browse_region(region, min_duration_seconds=600, max_duration_seconds=1200,
                                   min_views=100000, max_views=1000000, max_pages=2)
    assert [row["bvid"] for row in result["videos"]] == [bv(0), bv(1), bv(4)]
    assert result["scanned_pages"] == [1, 2]
    assert result["scanned_videos"] == 7
    assert result["excluded_missing_metrics"] == 1
    assert result["duplicate_videos"] == 1
    assert result["next_page"] == 3 and result["scan_limit_reached"]
    assert result["coverage"] == "scanned_pages_only"
    assert result["region"]["id"] == 1011


def test_filtered_search_preserves_next_page_for_short_platform_pages(browser):
    service, _ = browser
    result = service.search("synthetic", min_duration_seconds=600, max_duration_seconds=1200,
                            min_views=100000, max_views=1000000, duration_bucket=2)
    assert result["matched_count"] == 1 and result["next_page"] == 2
    assert result["videos"][0]["duration_seconds"] == 900
    assert result["videos"][0]["search_partition_id"] == 36
    both = service.search("synthetic", min_views=100000, duration_bucket=2, max_pages=2)
    assert both["scanned_videos"] == 2 and both["excluded_missing_metrics"] == 1
    assert both["next_page"] is None


def test_native_region_empty_status_is_not_a_platform_pause(browser):
    service, network = browser
    network.no_more = True
    result = service.browse_region("ai", max_pages=5)
    assert result["videos"] == [] and result["scanned_pages"] == [1]
    assert not result["has_more"] and not result["scan_limit_reached"]
    assert service.status()["pause"] is None


def test_scanning_is_limited_to_first_five_pages_even_when_requested_more(browser):
    service, network = browser
    result = service.browse_region("ai", page=2, max_pages=5)
    assert result["scanned_pages"] == [2, 3]
    assert result["next_page"] is None
    assert sum(request.url.path.endswith("/region/feed/rcmd") for request in network.calls) == 2


@pytest.mark.parametrize("region", ["188", "2096", "unknown"])
def test_legacy_and_subregion_ids_are_not_silently_used_as_native_main_regions(browser, region):
    service, network = browser
    with pytest.raises(ValueError, match="主分区"):
        service.browse_region(region)
    assert len(network.calls) == 1


def test_special_content_entry_is_explicitly_unsupported_by_video_feed(browser):
    service, _ = browser
    with pytest.raises(ValueError, match="不提供普通视频"):
        service.browse_region("番剧")


def test_invalid_configuration_does_not_fall_back_to_old_partition_numbers(browser):
    service, network = browser
    network.corrupt_config = True
    with pytest.raises(BilibiliError, match="配置格式无效"):
        service.regions()


@pytest.mark.parametrize("kwargs", [
    {"min_duration_seconds": 1200, "max_duration_seconds": 600},
    {"min_views": 1000000, "max_views": 100000},
    {"min_views": -1}, {"max_duration_seconds": True},
])
def test_invalid_ranges_are_rejected_before_network(browser, kwargs):
    service, network = browser
    with pytest.raises(ValueError):
        service.browse_region("ai", **kwargs)
    assert network.calls == []


@pytest.mark.parametrize("kwargs", [
    {"page": 0}, {"page": 6}, {"max_pages": 0}, {"max_pages": 6},
])
def test_invalid_scan_limits_do_not_fetch_native_configuration(browser, kwargs):
    service, network = browser
    with pytest.raises(ValueError):
        service.browse_region("ai", **kwargs)
    assert network.calls == []


def test_missing_metrics_only_exclude_when_the_corresponding_filter_is_active():
    row = {"duration_seconds": 900, "views": None}
    assert VideoFilters(600, 1200).match(row) == "matched"
    assert VideoFilters(600, 1200, min_views=0).match(row) == "missing_metrics"
