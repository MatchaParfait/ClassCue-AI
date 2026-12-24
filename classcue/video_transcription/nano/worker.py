"""Retain the legacy offline Nano worker adapter.

保留 Nano 退役模型的离线转写适配。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from classcue.core import TranscriptSegment
from classcue.paths import PROJECT_ROOT as ROOT
from classcue.video_transcription.errors import ASRSetupError
from classcue.video_transcription.resident_worker import ResidentWorker, start_owned_worker
from classcue.video_transcription.cpu import cpu_thread_policy
from classcue.video_transcription.nano.runtime import runtime_is_ready as nano_runtime_is_ready, runtime_python as nano_runtime_python
from classcue.video_transcription.nano.runtime import require_cuda as require_nano_cuda


class NanoWorker(ResidentWorker):
    model_label = "Fun-ASR-Nano"

    def __init__(self, device: str = "gpu") -> None:
        if device not in ("cpu", "gpu"):
            raise ValueError("Nano device must be cpu or gpu")
        self.device = device
        if not nano_runtime_is_ready(device):
            raise ASRSetupError(f"Nano {device.upper()} runtime is not ready; prepare the model first")
        if device == "gpu":
            require_nano_cuda()
        from classcue.video_transcription.torch_worker import runtime_environment

        log_dir = ROOT / ".runtime" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / f"nano-{device}-worker.log"
        policy = cpu_thread_policy(device)
        env = {**os.environ, **runtime_environment(device, policy["cpu_threads"])}
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"worker": "nano", "device": device, **policy}) + "\n")
            log.flush()
            start_owned_worker(self,
                [str(nano_runtime_python(device)), "-u", str(ROOT / "scripts" / "nano_worker.py"),
                 "--device", device],
                log=log, env=env, device=device, reader_name="nano-output",
            )

    def transcribe(self, audio_path: str | Path, paths: dict, progress, should_stop=None,
                   *, batch_size=None, cpu_threads=None):
        from classcue.storage.business_temp import WorkDirectory

        with WorkDirectory("timeline.wav") as temporary:
            try:
                request = {"audio_path": str(Path(audio_path).resolve()),
                           "recognizer": str(paths["recognizer"]), "vad": str(paths["vad"]),
                           "temporary_directory": temporary}
                if cpu_threads is not None:
                    request["cpu_threads"] = cpu_threads
                if batch_size is not None:
                    request["batch_size"] = batch_size
                event = self._request(request, progress, should_stop)
                return ([TranscriptSegment(**segment) for segment in event["segments"]],
                        int(event["duration_ms"]))
            except BaseException as error:
                self.close(primary_error=error)
                raise
