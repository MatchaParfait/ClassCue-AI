"""Send direct Qwen recognition and alignment requests.

向 Qwen 常驻进程发送识别和对齐请求。
"""

from __future__ import annotations

import os
from pathlib import Path

from classcue.core import TranscriptSegment
from classcue.paths import PROJECT_ROOT as ROOT
from classcue.video_transcription.errors import ASRSetupError
from classcue.video_transcription.resident_worker import ResidentWorker, start_owned_worker
from classcue.video_transcription.qwen.runtime import runtime_is_ready, runtime_python


class QwenWorker(ResidentWorker):
    model_label = "Qwen"

    def __init__(self) -> None:
        if not runtime_is_ready():
            raise ASRSetupError("Qwen 运行环境未就绪，请先准备所选模型。")
        log_dir = ROOT / ".runtime" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "qwen-worker.log"
        env = os.environ.copy()
        env.update({"PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        with self.log_path.open("a", encoding="utf-8") as log:
            start_owned_worker(self,
                [str(runtime_python()), "-u", str(ROOT / "scripts" / "qwen_worker.py")],
                log=log, env=env, device="gpu", reader_name="qwen-output",
            )

    def transcribe(self, audio_path: str | Path, paths: dict, progress, should_stop=None,
                   *, silence_options=None, audit_output=None):
        request = {"audio_path": str(Path(audio_path).resolve()),
                   "recognizer": str(paths["recognizer"]), "aligner": str(paths["aligner"])}
        if silence_options is not None:
            request["silence_options"] = silence_options
        if audit_output is not None:
            request["silence_audit_output"] = str(Path(audit_output).resolve())
        event = self._request(request, progress, should_stop)
        return [TranscriptSegment(**segment) for segment in event["segments"]], int(event["duration_ms"])

    def transcribe_batch(self, audio_paths, paths: dict, progress=None, batch_size=2, should_stop=None):
        request = {
            "audio_paths": [str(Path(path).resolve()) for path in audio_paths],
            "recognizer": str(paths["recognizer"]), "aligner": str(paths["aligner"]),
            "batch_size": batch_size,
        }
        event = self._request(request, progress, should_stop)
        return [
            ([TranscriptSegment(**s) for s in item["segments"]], int(item["duration_ms"]))
            for item in event["results"]
        ]
