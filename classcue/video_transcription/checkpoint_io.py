"""Read, write, and identify resumable work on disk.

持久读取、写入和校验可恢复任务的数据。
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from classcue.video_processing.control import ProcessingCancelled


CHECKPOINT_RUN_RECORD = "checkpoint-run.json"
_CHECKPOINTS = ContextVar("saved_transcript_checkpoints", default=None)


@dataclass(frozen=True)
class TranscriptCheckpoint:
    directory: Path
    generation: str


@contextmanager
def capture_transcript_checkpoints():
    checkpoints = []
    token = _CHECKPOINTS.set(checkpoints)
    try:
        yield checkpoints
    finally:
        _CHECKPOINTS.reset(token)


def begin_checkpoint_run(directory):
    """While holding run.lock, invalidate the previous approval before writing files."""
    checkpoint = TranscriptCheckpoint(Path(directory), uuid4().hex)
    atomic_json(checkpoint.directory / CHECKPOINT_RUN_RECORD, {"generation": checkpoint.generation})
    return checkpoint


def report_completed_checkpoint(checkpoint):
    if (checkpoints := _CHECKPOINTS.get()) is not None:
        checkpoints.append(checkpoint)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                    separators=(",", ":")).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def file_digest(path, should_stop=None):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        while block := source.read(2**20):
            if should_stop and should_stop():
                raise ProcessingCancelled("用户已请求停止处理")
            result.update(block)
    return result.hexdigest()


def model_identity(paths):
    return {
        name: [[str(file.relative_to(Path(path))), file.stat().st_size, file.stat().st_mtime_ns]
               for file in sorted(Path(path).rglob("*"))
               if file.is_file() and ".cache" not in file.parts]
        for name, path in paths.items()
    }
