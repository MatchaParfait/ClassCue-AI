"""Send direct FireRed requests through its dedicated worker protocol.

通过 FireRed 的独立协议发送识别请求。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Empty

from classcue.core import TranscriptSegment
from classcue.paths import PROJECT_ROOT as ROOT
from classcue.video_transcription.errors import ASRSetupError
from classcue.video_transcription.resident_worker import CheckpointWorker, ResidentWorker, start_owned_worker
from classcue.video_transcription.cpu import cpu_thread_policy
from classcue.video_transcription.firered.runtime import runtime_is_ready as firered_runtime_is_ready, runtime_python as firered_runtime_python
from classcue.video_processing.control import ProcessingCancelled
from classcue.video_transcription.resident_worker import _cleanup_resources


class FireRedGPUWorker(CheckpointWorker):
    """Run serial checkpointed requests in one task-owned CUDA process."""

    model_label = "FireRed GPU"
    device = "gpu"

    def __init__(self) -> None:
        log_dir = ROOT / ".runtime" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "firered-worker.log"
        env = {**os.environ, "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        with self.log_path.open("a", encoding="utf-8") as log:
            start_owned_worker(
                self, [str(firered_runtime_python()), "-u", str(ROOT / "scripts" / "firered_worker.py"),
                       "--serve"],
                log=log, env=env, device=self.device, reader_name="firered-gpu-output",
            )

class FireRedWorker(ResidentWorker):
    model_label = "FireRedWorker"

    def __init__(self, device: str = "gpu") -> None:
        if device not in ("gpu", "cpu"):
            raise ValueError("FireRed device must be gpu or cpu")
        self.device = device
        if not firered_runtime_is_ready(device):
            raise ASRSetupError("FireRedASR2 运行环境未就绪，请先准备所选模型。")
        log_dir = ROOT / ".runtime" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "firered-worker.log"
        env = os.environ.copy()
        env.update({"PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        if device == "cpu":
            from classcue.video_transcription.torch_worker import runtime_environment

            policy = cpu_thread_policy(device)
            env.update(runtime_environment(device, policy["cpu_threads"]))
            env["CUDA_VISIBLE_DEVICES"] = "-1"
        with self.log_path.open("a", encoding="utf-8") as log:
            if device == "cpu":
                log.write(json.dumps({"worker": "firered", "device": device, **policy}) + "\n")
                log.flush()
            start_owned_worker(self,
                [str(firered_runtime_python()), "-u", str(ROOT / "scripts" / "firered_direct_worker.py"),
                 "--device", device],
                log=log, env=env, device=device, reader_name="firered-output",
            )

    def transcribe(self, audio_path: str | Path, paths: dict, progress, should_stop=None):
        from classcue.storage.business_temp import WorkDirectory

        temporary = WorkDirectory("timeline.wav")
        request = {"audio_path": str(Path(audio_path).resolve()),
                   "recognizer": str(paths["recognizer"]),
                   "vad": str(paths["vad"] / "VAD"),
                   "temporary_directory": temporary.name,
                   "device": getattr(self, "device", "gpu")}
        primary_error = None
        try:
            if should_stop and should_stop():
                raise ProcessingCancelled("用户已请求停止处理")
            self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
            self.process.stdin.flush()
            while True:
                try:
                    line = self.events.get(timeout=0.5)
                except Empty:
                    if should_stop and should_stop():
                        raise ProcessingCancelled("用户已请求停止处理")
                    exitcode = self.process.poll()
                    if exitcode is not None:
                        raise ASRSetupError(
                            f"FireRedASR2 工作进程已退出（PID {self.process.pid}，"
                            f"退出码 {exitcode}），详情见 {self.log_path}"
                        )
                    continue
                if line is None:
                    raise ASRSetupError(
                        f"FireRedASR2 工作进程已退出（退出码 {self.process.poll()}），详情见 {self.log_path}"
                    )
                event = json.loads(line)
                if event["event"] == "progress":
                    if should_stop and should_stop():
                        raise ProcessingCancelled("用户已请求停止处理")
                    if progress:
                        progress(event["fraction"], event["message"])
                elif event["event"] == "result":
                    return [TranscriptSegment(**segment) for segment in event["segments"]], int(event["duration_ms"])
                elif event["event"] == "error":
                    raise ASRSetupError(
                        f"FireRedASR2 转写失败：{event['message']}；详情见 {self.log_path}"
                    )
        except (Empty, BrokenPipeError, OSError, ValueError) as exc:
            primary_error = exc
            self.close(primary_error=exc)
            raise ASRSetupError(f"FireRedASR2 工作进程通信失败，详情见 {self.log_path}") from exc
        except BaseException as exc:
            primary_error = exc
            self.close(primary_error=exc)
            raise
        finally:
            # The parent owns cleanup even when stopping the worker prevents its finally blocks.
            _cleanup_resources([("temporary_cleanup", temporary.cleanup)],
                               primary_error=primary_error)
