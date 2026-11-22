"""Stage streamed video uploads and release resources after disk I/O stops.
将上传的视频分块写入暂存文件，等待磁盘操作结束后释放资源。
"""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import os


class UploadTooLarge(ValueError):
    """The upload exceeded the accepted byte limit."""


@asynccontextmanager
async def upload_io_context(factory, run_io):
    manager = None
    entered = False

    async def exit_context(*exc_info):
        if entered:
            return await run_io(manager.__exit__, *exc_info)

    def enter_context():
        nonlocal manager, entered
        manager = factory()
        resource = manager.__enter__()
        entered = True
        return resource

    async with AsyncExitStack() as cleanup:
        # Register cleanup before cancellation can interrupt resource acquisition.
        cleanup.push_async_exit(exit_context)
        resource = await run_io(enter_context)
        yield resource


async def _checked_chunks(chunks, checkpoint):
    stream = aiter(chunks)
    while True:
        checkpoint()
        read = asyncio.create_task(anext(stream))
        try:
            while not read.done():
                await asyncio.wait({read}, timeout=0.1)
                checkpoint()
            chunk = read.result()
        except StopAsyncIteration:
            return
        finally:
            if not read.done():
                read.cancel()
                try:
                    await read
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
            elif not read.cancelled():
                # If the checkpoint failed as the read completed, retrieve its exception.
                read.exception()
        yield chunk


async def stage_upload(source, chunks, *, max_bytes, run_io, checkpoint=None):
    size = 0
    if checkpoint is not None:
        chunks = _checked_chunks(chunks, checkpoint)
    async with upload_io_context(lambda: source.open("wb"), run_io) as output:
        async for chunk in chunks:
            size += len(chunk)
            if size > max_bytes:
                raise UploadTooLarge("视频超过 1GB，请压缩后再导入")
            await run_io(output.write, chunk)
        await run_io(output.flush)
        await run_io(os.fsync, output.fileno())
    if size == 0:
        raise ValueError("视频文件为空")
