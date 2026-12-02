"""Hız sınırlama (rate-limit) ve güvenlik/CAPTCHA hata sınıfları."""

from __future__ import annotations

import asyncio
import time
from typing import Optional


class RateLimitError(RuntimeError):
    """Hedef sunucu hız sınırına (HTTP 429) ulaşıldığında fırlatılır."""

    def __init__(self, message: str, retry_after: float = 30.0) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CaptchaRequiredError(RuntimeError):
    """Hedef sunucu insan doğrulaması / CAPTCHA istediğinde işlemi durdurmak için fırlatılır."""


class TokenBucket:
    """Asenkron token-bucket hız sınırlayıcı (resmî sunuculara saygılı erişim için)."""

    def __init__(self, capacity: int = 1, refill_seconds: float = 3.5) -> None:
        self.capacity = float(max(1, capacity))
        self.refill_per_s = 1.0 / max(0.1, refill_seconds)
        self._tokens = float(max(1, capacity))
        self._last = time.monotonic()
        self._not_before = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self, max_wait: Optional[float] = None) -> None:
        deadline = (time.monotonic() + max_wait) if max_wait is not None else None
        while True:
            async with self._lock:
                now = time.monotonic()
                if now < self._not_before:
                    wait_s = self._not_before - now
                else:
                    self._tokens = min(
                        self.capacity,
                        self._tokens + (now - self._last) * self.refill_per_s,
                    )
                    self._last = now
                    if self._tokens >= 1.0:
                        self._tokens -= 1.0
                        return
                    wait_s = (1.0 - self._tokens) / self.refill_per_s

            if deadline is not None and wait_s > (deadline - time.monotonic()):
                raise RateLimitError(
                    f"Yerel hız sınırı bekleme süresi aşıldı ({wait_s:.1f}s).",
                    retry_after=wait_s,
                )
            await asyncio.sleep(wait_s)

    def pause_for(self, seconds: float) -> None:
        """Sunucudan 429 geldiğinde belirtilen süre boyunca istekleri duraklatır."""
        bounded = max(1.0, min(seconds, 120.0))
        self._not_before = max(self._not_before, time.monotonic() + bounded)
        self._tokens = 0.0
        self._last = time.monotonic()
