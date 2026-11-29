"""Verify the packaged PowerShell/stdio startup with a dedicated test home.
使用独立测试目录验证插件清单中的 PowerShell 和 MCP 启动流程。
"""

import asyncio
import json
import os
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "account_status", "search_videos", "browse_popular", "get_video", "get_subtitles",
    "open_video", "login_start", "login_poll", "login_cancel", "logout", "resume",
    "list_regions", "browse_region", "get_video_parts_batch", "search_subtitles_batch",
}


async def main():
    test_home = os.environ.get("BILIBILI_MCP_HOME")
    if not test_home:
        raise SystemExit("Set BILIBILI_MCP_HOME to a test-only directory prepared with scripts/setup.ps1.")
    manifest = json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT.parents[1] / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
    entry = next(plugin for plugin in market["plugins"] if plugin["name"] == manifest["name"])
    assert (ROOT.parents[1] / entry["source"]["path"]).resolve() == ROOT
    assert (ROOT / manifest["skills"] / "bilibili-question-search" / "SKILL.md").is_file()
    config = json.loads((ROOT / manifest["mcpServers"]).read_text(encoding="utf-8"))["mcpServers"]["bilibili"]
    params = StdioServerParameters(
        command=config["command"],
        args=[arg.replace("${PLUGIN_ROOT}", str(ROOT)) for arg in config["args"]],
        env={**config["env"], "BILIBILI_MCP_HOME": test_home},
    )
    # A cold Windows CI run has taken around 25 seconds even when it passes.
    phase = "starting the PowerShell launcher and initializing MCP"
    try:
        with anyio.fail_after(75):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    initialized = await session.initialize()
                    phase = "listing the registered tools"
                    tools = await session.list_tools()
                    assert {tool.name for tool in tools.tools} == EXPECTED
                    schemas = {tool.name: tool.inputSchema for tool in tools.tools}
                    for name in ("browse_region", "browse_popular", "search_videos"):
                        assert {"min_duration_seconds", "max_duration_seconds", "min_views", "max_views",
                                "max_pages"} <= schemas[name]["properties"].keys()
                    phase = "checking the test account status"
                    result = await session.call_tool("account_status", {})
                    assert not result.isError
                    state = json.loads(result.content[0].text)
                    assert not state["configured"] and state["pause"] is None
                    for name, inputs in [
                        ("get_video", {"video": "https://evil.example/"}),
                        ("get_video_parts_batch", {"videos": ["https://evil.example/"]}),
                        ("search_subtitles_batch", {"targets": ["https://evil.example/"],
                                                   "term_groups": {"闭包": ["闭包", "B包"]}}),
                    ]:
                        phase = f"checking input validation for {name}"
                        assert (await session.call_tool(name, inputs)).isError
                    phase = "closing the MCP session and PowerShell process"
    except TimeoutError as error:
        raise TimeoutError(f"Bilibili launcher smoke test timed out while {phase}") from error
    print(f"Marketplace PowerShell launcher ready ({initialized.protocolVersion}, {len(EXPECTED)} tools)", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
