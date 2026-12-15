"""小工具：重試（exponential backoff）。"""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")


def with_retry(
    fn: Callable[[], T],
    what: str,
    attempts: int = 3,
    base_delay: float = 2.0,
    giveup: Callable[[Exception], bool] = lambda e: False,
    slow: Callable[[Exception], bool] | None = None,
    slow_attempts: int = 5,
    slow_base_delay: float = 15.0,
) -> T:
    """呼叫 fn，失敗時 exponential backoff 重試；giveup(e) 為真則立即拋出。
    slow(e) 為真的錯誤（如 429／503 限流）改用較長的退避：最多 slow_attempts 次、起始 slow_base_delay 秒。"""
    i = 0
    while True:
        i += 1
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - 外部 API 例外種類繁多，統一處理
            is_slow = slow is not None and slow(e)
            limit = max(attempts, slow_attempts) if is_slow else attempts
            if i >= limit or giveup(e):
                raise
            delay = (slow_base_delay if is_slow else base_delay) * 2 ** (i - 1)
            log.warning("%s 失敗（第 %d/%d 次）：%s；%.0f 秒後重試", what, i, limit, e, delay)
            time.sleep(delay)
