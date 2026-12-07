"""Launch, communicate with, and close resident ASR workers.

启动和回收常驻转写进程，并读取进度、字幕和错误。
"""

import json
import os
from queue import Empty, Queue
import signal
import subprocess
from threading import Thread

from classcue.core import TranscriptSegment
from classcue.diagnostics import get_logger, log_exception
from classcue.owned_process import WindowsJob
from classcue.paths import PROJECT_ROOT as ROOT
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_transcription.cpu import worker_creationflags
from classcue.video_transcription.errors import ASRSetupError

LOGGER = get_logger(__name__)


def _cleanup_resources(steps, *, primary_error=None, **context):
    errors = []
    for stage, operation in steps:
        try:
            operation()
        except Exception as error:
            errors.append(error)
            log_exception(LOGGER, "ASR resource cleanup failed", exc=error, stage=stage, **context)
    if errors and primary_error is None:
        raise errors[0]


def start_owned_worker(worker, command, *, log, env, device, reader_name):
    worker.events = Queue()
    worker.reader = Thread(target=worker._read_events, daemon=True, name=reader_name)
    worker.job = None
    worker._owns_process_group = os.name != "nt"
    worker.process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
        text=True, encoding="utf-8", cwd=ROOT, env=env,
        creationflags=worker_creationflags(device) | (4 if os.name == "nt" else 0),
        start_new_session=worker._owns_process_group,
    )
    try:
        if os.name == "nt":
            worker.job = WindowsJob(worker.process)
            worker.job.resume(worker.process)
        worker.reader.start()
    except BaseException as error:
        worker.close(primary_error=error)
        raise


class ResidentWorker:
    model_label = "ASR"

    def _read_events(self) -> None:
        try:
            for line in self.process.stdout:
                self.events.put(line)
        finally:
            self.events.put(None)

    def close(self, *, primary_error=None) -> None:
        def close_tree():
            job = getattr(self, "job", None)
            if job is not None:
                job.close()
            elif self.process.poll() is None and os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            elif getattr(self, "_owns_process_group", False):
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

        def terminate():
            if self.process.poll() is None:
                self.process.terminate()

        def wait_soft():
            if self.process.poll() is None:
                try:
                    self.process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    pass

        def kill():
            if self.process.poll() is None:
                self.process.kill()

        def reap():
            if self.process.poll() is None:
                self.process.wait(timeout=15)

        steps = [("process_tree", close_tree), ("terminate", terminate),
                 ("wait_soft", wait_soft), ("kill", kill), ("wait", reap)]
        if self.process.stdin:
            steps.append(("stdin_close", self.process.stdin.close))
        if getattr(self.reader, "ident", True) is not None:
            steps.append(("reader_join", lambda: self.reader.join(timeout=5)))
        if self.process.stdout:
            steps.append(("stdout_close", self.process.stdout.close))
        _cleanup_resources(
            steps, primary_error=primary_error,
            model=getattr(self, "model_label", type(self).__name__),
            device=getattr(self, "device", None), pid=getattr(self.process, "pid", None),
        )

    def _request(self, request, progress, should_stop=None, *, on_event=None):
        if should_stop and should_stop():
            raise ProcessingCancelled("用户已请求停止处理")
        try:
            self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            self._communication_error(exc, "request_write")
        while True:
            try:
                line = self.events.get(timeout=0.5)
            except Empty:
                if should_stop and should_stop():
                    failure = ProcessingCancelled("用户已请求停止处理")
                    self.close(primary_error=failure)
                    raise failure
                exitcode = self.process.poll()
                if exitcode is not None:
                    failure = ASRSetupError(
                        f"{self.model_label} 工作进程已退出（PID {self.process.pid}，"
                        f"退出码 {exitcode}），详情见 {self.log_path}"
                    )
                    self.close(primary_error=failure)
                    raise failure
                continue
            if line is None:
                raise ASRSetupError(
                    f"{self.model_label} 工作进程已退出（退出码 {self.process.poll()}），详情见 {self.log_path}"
                )
            try:
                event = json.loads(line)
                if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                    raise ValueError("Worker event must be a JSON object with an event name")
            except (ValueError, TypeError) as exc:
                self._communication_error(exc, "event_decode")
            if on_event and on_event(event):
                continue
            try:
                kind = event["event"]
                if kind == "progress":
                    if (isinstance(event.get("fraction"), bool)
                            or not isinstance(event.get("fraction"), (int, float))
                            or not isinstance(event.get("message"), str)):
                        raise ValueError("Worker progress event is missing valid fields")
                elif kind in ("error", "resource_paused"):
                    if not isinstance(event.get("message"), str):
                        raise ValueError("Worker failure event is missing a message")
                elif kind == "result":
                    if (not ("results" in event or "segments" in event)
                            or ("segments" in event and "duration_ms" not in event)):
                        raise ValueError("Worker result event is missing output fields")
                elif kind == "transcript_preview":
                    if not isinstance(event.get("segments"), list):
                        raise ValueError("Worker preview event is missing subtitle rows")
                    preview = [TranscriptSegment(**item) for item in event["segments"]]
                else:
                    raise ValueError("Worker event name is not supported")
            except (ValueError, TypeError, KeyError) as exc:
                self._communication_error(exc, "event_decode")
            if kind in ("progress", "transcript_preview"):
                if should_stop and should_stop():
                    failure = ProcessingCancelled("用户已请求停止处理")
                    self.close(primary_error=failure)
                    raise failure
                if kind == "transcript_preview":
                    from classcue.video_transcription.transcript_events import emit_transcript_preview
                    emit_transcript_preview(preview)
                elif progress:
                    progress(event["fraction"], event["message"])
            elif kind == "result":
                return event
            elif kind == "resource_paused":
                raise ResourcePaused(event["message"], failure=event.get("failure"))
            elif kind == "error":
                raise ASRSetupError(f"{self.model_label} 转写失败：{event['message']}；详情见 {self.log_path}")

    def _communication_error(self, exc, stage):
        context = {
            "model": self.model_label, "device": getattr(self, "device", "gpu"),
            "pid": getattr(self.process, "pid", None), "exitcode": self.process.poll(),
            "stage": stage, "error_type": type(exc).__name__,
            "errno": getattr(exc, "errno", None), "winerror": getattr(exc, "winerror", None),
            "worker_log": str(self.log_path),
        }
        log_exception(LOGGER, "ASR worker communication failed", exc=exc, **context)
        raise ASRSetupError(
            f"{self.model_label} 工作进程通信失败（{context['error_type']}，"
            f"PID {context['pid']}，退出码 {context['exitcode']}），详情见 {self.log_path}"
        ) from exc


class CheckpointWorker(ResidentWorker):
    """Send a checkpoint file to a worker and forward its per-attempt events."""

    def attempt(self, request_path, output, on_line, should_stop):
        def forward(event):
            if should_stop and should_stop():
                raise ProcessingCancelled("用户已请求停止处理")
            if event["event"] == "result":
                return False
            on_line(json.dumps(event, ensure_ascii=True) + "\n")
            return True

        response = self._request(
            {"request": str(request_path), "output": str(output)},
            progress=None, should_stop=should_stop, on_event=forward,
        )
        result = response.get("results")
        if not isinstance(result, dict) or type(result.get("returncode")) is not int:
            raise ASRSetupError(f"{self.model_label} 工作进程返回了无效的退出状态，详情见 {self.log_path}")
        return result["returncode"]
