import asyncio
import base64
import json
from pathlib import Path

import httpx
import pytest
from mcp.types import ImageContent, TextContent

import server
from bili_mcp.service import BrowserService


@pytest.mark.parametrize("show_in_chat", [False, True])
def test_login_returns_native_mcp_image_and_optional_chat_path(tmp_path, monkeypatch, show_in_chat):
    def generate(request):
        assert request.url.path.endswith("/qrcode/generate")
        return httpx.Response(200, json={"code": 0, "data": {
            "qrcode_key": "synthetic-private-qr-key",
            "url": "https://account.bilibili.com/h5/account-h5/auth/scan-web?auth_code=synthetic",
        }})

    service = BrowserService(tmp_path, transport=httpx.MockTransport(generate))
    monkeypatch.setattr(server, "_service", service)
    content = asyncio.run(server.mcp.call_tool("login_start", {"show_in_chat": True} if show_in_chat else {}))
    assert isinstance(content, list) and len(content) == 2
    assert isinstance(content[0], TextContent)
    state = json.loads(content[0].text)
    assert state["status"] == "waiting_scan"
    assert "synthetic-private-qr-key" not in content[0].text
    assert "image" not in state
    assert isinstance(content[1], ImageContent)
    assert content[1].mimeType == "image/png"
    png = base64.b64decode(content[1].data)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    if show_in_chat:
        path = Path(state["qr_image_path"])
        assert path.parent == tmp_path / "chat-qr"
        assert path.read_bytes() == png
        asyncio.run(server.mcp.call_tool("login_cancel", {"session_id": state["session_id"]}))
        assert not path.exists()
    else:
        assert "qr_image_path" not in state
