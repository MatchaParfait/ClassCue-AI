"""One cancellable heavy folder scan per desktop server, separate from the job/import locks."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import Event, Lock
from time import monotonic

from starlette.requests import ClientDisconnect

from classcue.desktop import bundle_format as fmt
from classcue.device_exchange.share import ShareError


@dataclass(eq=False)
class Scan:
    key: tuple[str, int, str]
    stopped: Event = field(default_factory=Event)

    def check(self):
        if self.stopped.is_set():
            raise ShareError("本次学习包校验已取消，未导入学习资料", 409)


class ScanLane:
    def __init__(self):
        self.lock = Lock()
        self.active: Scan | None = None
        self.cancellations = OrderedDict()

    def cancel(self, scope, scan_id: str):
        key = (scope.library_id, scope.folder_id, scan_id)
        with self.lock:
            # The UI may close while its initial HTTP request is still in transit.
            self.cancellations[key] = monotonic() + 30
            self.cancellations.move_to_end(key)
            if len(self.cancellations) > 32:
                self.cancellations.popitem(last=False)
            if self.active and self.active.key == key:
                self.active.stopped.set()
                return True
            return False

    def _begin(self, scope, scan_id):
        key = (scope.library_id, scope.folder_id, scan_id or token_urlsafe(24))
        with self.lock:
            if self.cancellations.get(key, 0) > monotonic():
                raise ShareError("本次学习包校验已取消", 409)
            if self.active:
                raise ShareError("已有文件夹学习包校验正在运行；如刚取消，请等当前一条结束后再试", 409)
            self.active = Scan(key)
            return self.active

    def _finish(self, scan):
        with self.lock:
            if self.active is scan:
                self.active = None

    async def run(self, request, scope, scan_id, action, *, upload=False):
        scan = self._begin(scope, scan_id)
        future = watcher = None
        data = None
        try:
            if upload:
                data = bytearray()
                async for chunk in request.stream():
                    scan.check()
                    if len(data) + len(chunk) > fmt.MAX_FILE:
                        raise ShareError("文件夹学习包超过 96 MiB", 413)
                    data.extend(chunk)
            scan.check()

            async def watch_disconnect():
                # The body is already consumed. A blocking ASGI receive crosses middleware
                # task-group boundaries that a zero-timeout is_disconnected() poll cannot.
                try:
                    while True:
                        if (await request.receive())["type"] == "http.disconnect":
                            scan.stopped.set()
                            return
                except ClientDisconnect:
                    scan.stopped.set()

            watcher = asyncio.create_task(watch_disconnect())

            def work():
                # Only the worker releases the lane once submitted. Losing an HTTP connection
                # cannot open a second slot while this thread is still reading the current video.
                try:
                    scan.check()
                    result = action(scan.check, data)
                    scan.check()
                    return result
                finally:
                    self._finish(scan)

            future = asyncio.get_running_loop().run_in_executor(None, work)
            return await asyncio.shield(future)
        except ClientDisconnect:
            scan.stopped.set()
            raise ShareError("文件夹学习包上传已断开，未导入资料", 409) from None
        except BaseException:
            scan.stopped.set()
            if future is not None and not future.done():
                future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            raise
        finally:
            if future is None:
                self._finish(scan)
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
