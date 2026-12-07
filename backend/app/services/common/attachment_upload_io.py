"""中文: 在取消请求前结算附件 I/O。 / EN: Settle attachment I/O before propagating cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

import anyio

_T = TypeVar("_T")


async def finish_upload_io(work: Awaitable[_T]) -> _T:
    """中文: 等待已启动的 I/O 结束，再传播请求取消，避免后台写入追过补偿。

    EN: Finish started I/O before propagating cancellation so writes cannot race cleanup.
    """
    task = asyncio.ensure_future(work)
    cancellation: asyncio.CancelledError | None = None
    with anyio.CancelScope(shield=True):
        while True:
            try:
                result = await asyncio.shield(task)
                break
            except asyncio.CancelledError as exc:
                if task.cancelled():
                    raise
                cancellation = exc
            except BaseException:
                if cancellation is not None:
                    raise cancellation
                raise
    if cancellation is not None:
        raise cancellation
    await anyio.lowlevel.checkpoint_if_cancelled()
    return result
