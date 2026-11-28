"""Check ordered PPT blocks through the installed Agent runtimes with local model stubs."""

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread

import pytest
from PIL import Image

from tests.test_clip_discussion import app_clip, read, share
from tests.test_codex_video_clip import clip


@pytest.fixture
def connection(app_clip, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required")
    clip_id = share(app_clip, 15_000, 90_000)
    response = read(app_clip, clip_id).json()
    root = Path(__file__).resolve().parents[1]
    folder = tmp_path / "integrations" / "codex-desktop"
    folder.mkdir(parents=True)
    entry = folder / "server.bundle.mjs"
    shutil.copyfile(root / "integrations/codex-desktop/server.bundle.mjs", entry)
    shutil.copytree(root / "classcue", tmp_path / "classcue",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    scripts = tmp_path / "scripts"
    shutil.copytree(root / "scripts", scripts, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    runtime = tmp_path / ".runtime"
    runtime.mkdir()
    (runtime / "course_tools_auth.json").write_text(json.dumps({"token": "x" * 32}), encoding="utf-8")
    saved_library = "f" * 12
    settings = tmp_path / "data" / "asr_storage.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"library_identity": {
        "id": saved_library, "database": str(tmp_path / "data/library/project.db"),
    }}), encoding="utf-8")
    calls = []

    class AppHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path == "/api/health":
                self.reply(200, {"service": "classroom-video-study", "library_id": saved_library,
                                 "instance_id": "clip-test"})
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/api/clip-discussion/read":
                self.send_error(404)
                return
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if payload["library_id"] != saved_library or self.headers.get("Authorization") != "Bearer " + "x" * 32:
                self.send_error(403)
                return
            calls.append(payload["arguments"])
            result = read(app_clip, **payload["arguments"])
            self.reply(result.status_code, result.json())

        def reply(self, status, value):
            output = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(output)))
            self.end_headers()
            self.wfile.write(output)

    with running_server(AppHandler) as server:
        (runtime / "frontend_state.json").write_text(json.dumps({
            "api_port": server.server_port, "instance_id": "clip-test", "status": "running",
        }), encoding="utf-8")
        yield node, [str(entry), "--clips", sys.executable], clip_id, response, calls


@contextmanager
def running_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@contextmanager
def model_stub(answer):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            if self.headers.get("Content-Type", "").startswith("multipart/"):
                self.send_error(404)  # Exercise the Messages route's inline image fallback.
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(request)
            events = answer(request)
            body = "".join(f"event: {kind}\ndata: {json.dumps({'type': kind, **event})}\n\n"
                           for kind, event in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with running_server(Handler) as server:
        yield f"http://127.0.0.1:{server.server_port}", seen


def _environment():
    return {key: value for key, value in os.environ.items()
            if not key.endswith(("API_KEY", "AUTH_TOKEN")) and not key.startswith("CLASSROOM_")}


def assert_ordered_evidence(blocks, image_type, encode_image, response):
    kinds = [block["type"] for block in blocks]
    indices = [index for index, kind in enumerate(kinds) if kind == image_type]
    assert len(indices) == 2, kinds
    first, second = indices
    assert any("00:00:15.000" in block.get("text", "") for block in blocks[:first])
    assert any("00:01:20.000" in block.get("text", "") for block in blocks[first + 1:second])
    assert any("教师字幕" in block.get("text", "") and "00:00:10.000" in block.get("text", "")
               for block in blocks[second + 1:])
    images = [part["data"] for part in response["content"] if part["type"] == "image"]
    def pixels(data):
        with Image.open(BytesIO(base64.b64decode(data))) as image:
            return image.convert("RGB").tobytes()
    assert [pixels(encode_image(blocks[index])) for index in indices] == [pixels(data) for data in images]


@pytest.mark.skipif(not os.getenv("CLASSCUE_TEST_CODEX_EXECUTABLE"), reason="isolated Codex opt-in")
def test_codex_receives_ppt_before_transcript(connection, tmp_path):
    node, args, clip_id, response, calls = connection
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    profile = tmp_path / "codex"
    profile.mkdir()

    def answer(request):
        namespace = next((tool["name"] for tool in request["tools"] if tool["type"] == "namespace"
                          and any(child["name"] == "read_clip" for child in tool["tools"])), None)
        if any(item.get("type") == "function_call_output" for item in request["input"]):
            item = {"type": "message", "id": "msg_done", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": "Synthetic evidence checked.", "annotations": []}]}
        else:
            name = "read_clip" if namespace else next(
                tool["name"] for tool in request["tools"] if tool.get("name", "").endswith("__read_clip"))
            item = {"type": "function_call", "id": "fc_clip", "call_id": "call_clip", "name": name,
                    "arguments": json.dumps({"clip_id": clip_id}), "status": "completed"}
            if namespace:
                item["namespace"] = namespace
        return [
            ("response.created", {"response": {"id": "resp_synthetic", "status": "in_progress"}}),
            ("response.output_item.added", {"output_index": 0, "item": item}),
            ("response.output_item.done", {"output_index": 0, "item": item}),
            ("response.completed", {"response": {"id": "resp_synthetic", "status": "completed", "output": [item],
                                                 "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}}),
        ]

    with model_stub(answer) as (url, requests):
        (profile / "config.toml").write_text("\n".join([
            'model = "gpt-5.4"', 'model_provider = "synthetic"', 'approval_policy = "never"',
            'features.remote_plugin = false', '[model_providers.synthetic]', 'name = "Local model stub"',
            f'base_url = "{url}/v1"', 'wire_api = "responses"', 'requires_openai_auth = false',
            '[mcp_servers.classcue_clip]', f'command = {json.dumps(node)}', f'args = {json.dumps(args)}',
        ]), encoding="utf-8")
        result = subprocess.run([
            os.environ["CLASSCUE_TEST_CODEX_EXECUTABLE"], "exec", "--json", "--skip-git-repo-check",
            "-C", str(workspace), f"Use ClassCue read_clip for {clip_id}",
        ], env={**_environment(), "CODEX_HOME": str(profile)}, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=50)
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == [{"clip_id": clip_id}]
    blocks = next(item["output"] for request in requests for item in request["input"]
                  if item.get("type") == "function_call_output")
    assert_ordered_evidence(blocks, "input_image", lambda block: block["image_url"].split(",", 1)[1], response)


@pytest.mark.skipif(not os.getenv("CLASSCUE_TEST_DSH_EXECUTABLE"), reason="isolated DeepSeek Harness opt-in")
def test_dsh_receives_ppt_before_transcript(connection, tmp_path):
    node, args, clip_id, response, calls = connection
    executable = Path(os.environ["CLASSCUE_TEST_DSH_EXECUTABLE"])
    cli = executable.parent / "resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
    patch = tmp_path / "mcp.yml"
    patch.write_text("\n".join([
        "- insert:", "    - id: mcp-classcue-clip", "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:", "        serverName: classcue_clip", "        transport: stdio",
        f"        command: {json.dumps(node)}", f"        args: {json.dumps(args)}",
    ]), encoding="utf-8")

    def answer(request):
        name = next((tool.get("name") for tool in request.get("tools", [])
                     if tool.get("name", "").endswith("__read_clip")), None)
        saw_result = any(block.get("type") == "tool_result" for item in request["messages"] for block in item["content"])
        tool_use = name and not saw_result
        content = ({"type": "tool_use", "id": "toolu_clip", "name": name, "input": {}} if tool_use
                   else {"type": "text", "text": ""})
        delta = ({"type": "input_json_delta", "partial_json": json.dumps({"clip_id": clip_id})} if tool_use
                 else {"type": "text_delta", "text": "Synthetic evidence checked."})
        stop = "tool_use" if tool_use else "end_turn"
        events = [
            {"type": "message_start", "message": {"id": "msg_clip", "type": "message", "role": "assistant",
                                                 "model": request["model"], "content": [], "stop_reason": None,
                                                 "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": content},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
             "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ]
        return [(event["type"], event) for event in events]

    with model_stub(answer) as (url, requests):
        result = subprocess.run([
            str(executable), "--expose-internals", str(cli), "headless", "--patch", str(patch),
            "--json", f"Use ClassCue read_clip for {clip_id}",
        ], cwd=tmp_path, env={**_environment(), "DSH_HOME": str(tmp_path / "dsh"),
                             "DSH_AGENTS_HOME": str(tmp_path / "agents"),
                             "ELECTRON_RUN_AS_NODE": "1", "DEEPSEEK_BASE_URL": url,
                             "DEEPSEEK_API_KEY": "sk-" + "0" * 32, "DSH_TELEMETRY_MODE": "OFF"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
    assert result.returncode == 0, result.stderr[-5000:]
    assert calls == [{"clip_id": clip_id}]
    blocks = next(block["content"] for request in requests for item in request["messages"]
                  for block in item["content"] if block["type"] == "tool_result")
    assert_ordered_evidence(blocks, "image", lambda block: block["source"]["data"], response)
