"""Coordinate registration and queryable receipts for both video import sources.
统一协调本机路径和浏览器上传的入库过程，并保留可查询的回执。
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from .operation import ImportCancelled, ImportOperation


class ImportStartConflict(ValueError):
    """The reserved import operation cannot be started."""


class VideoImportExecutor:
    """Run a reserved import from source preparation through its recoverable result."""

    def __init__(self, task_lock, ensure_file_changes_allowed, register_video, build_receipt, describe_error):
        self.task_lock = task_lock
        self.ensure_file_changes_allowed = ensure_file_changes_allowed
        self.register_video = register_video
        self.build_receipt = build_receipt
        self.describe_error = describe_error

    @staticmethod
    def _start(operation: ImportOperation, filename: str | None) -> None:
        try:
            operation.start(filename)
        except (ImportCancelled, ValueError) as error:
            raise ImportStartConflict(str(error)) from error

    @contextmanager
    def _locked(self, operation: ImportOperation):
        while not self.task_lock.acquire(timeout=0.1):
            operation.checkpoint()
        try:
            operation.checkpoint()
            self.ensure_file_changes_allowed(operation)
            yield
        finally:
            self.task_lock.release()

    def _register(self, operation: ImportOperation, source: str | Path, filename: str | None, *,
                  display_name: str | None = None, browser_upload: bool = False) -> dict:
        with self._locked(operation):
            video_id, _path, existed, warning = self.register_video(
                source, filename, browser_upload=browser_upload, operation=operation,
            )
            receipt = self.build_receipt(video_id, existed, warning, display_name, operation.secondary_for)
            if receipt is None:
                raise ValueError("副视角关联已变化，请核对主视频后重试")
            return receipt

    def _finish(self, operation: ImportOperation, result: dict | None, error: str | None = None) -> dict:
        if result is None and operation.video_id is not None and (
            operation.secondary_for is None or operation.secondary_bound
        ):
            warning = f"已入库，但收尾未完成：{error}" if error else None
            try:
                result = self.build_receipt(operation.video_id, operation.existed, warning, None, operation.secondary_for)
            except Exception as exc:
                detail = self.describe_error(exc)
                error = f"视频已入库，无法生成导入回执：{detail}"
        return operation.finish(result, error)

    def import_path(self, operation: ImportOperation, source: str | Path, filename: str | None,
                    *, display_name: str | None = None) -> dict:
        self._start(operation, filename or Path(source).name)
        try:
            result = self._register(operation, source, filename, display_name=display_name)
        except Exception as error:
            return self._finish(operation, None, self.describe_error(error))
        return self._finish(operation, result)

    async def import_upload(self, operation: ImportOperation, filename: str, *,
                            prepare_source, receive_source, run_io) -> dict:
        self._start(operation, filename)
        result, error = None, None

        def prepare():
            with self._locked(operation):
                return prepare_source(operation, filename)

        try:
            source = await run_io(prepare)
            await receive_source(operation, source)
            result = await run_io(partial(self._register, operation, source, filename, browser_upload=True))
        except asyncio.CancelledError:
            operation.cancel()
            await run_io(self._finish, operation, result, "上传连接已中断")
            raise
        except Exception as exc:
            error = self.describe_error(exc)
        return await run_io(self._finish, operation, result, error)
