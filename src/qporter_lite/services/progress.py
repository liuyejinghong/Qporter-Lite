from __future__ import annotations

import sys
import time

from tqdm import tqdm


def _format_duration(seconds: float) -> str:
    whole = max(int(seconds), 0)
    minutes, secs = divmod(whole, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class ProgressReporter:
    def __init__(
        self,
        *,
        total: int,
        desc: str,
        unit: str,
        tty: bool | None = None,
        plain_step: float = 0.05,
    ) -> None:
        self.total = max(total, 0)
        self.desc = desc
        self.unit = unit
        self._tty = sys.stderr.isatty() if tty is None else tty
        self._start_time = time.monotonic()
        self._last_value = 0
        self._last_fraction = -1.0
        self._closed = False
        self._plain_step = plain_step
        self._bar: tqdm | None = None

        if self._tty:
            self._bar = tqdm(total=self.total, desc=self.desc, unit=self.unit)
        else:
            self._emit_plain(0)

    def update(self, current: int, total: int | None = None) -> None:
        if total is not None:
            self.total = max(total, 0)
            if self._bar is not None:
                self._bar.total = self.total

        bounded = min(max(current, 0), self.total) if self.total else max(current, 0)

        if self._bar is not None:
            self._bar.update(max(bounded - self._bar.n, 0))
            return

        if self.total == 0:
            self._emit_plain(0)
            return

        fraction = bounded / self.total
        should_emit = (
            bounded == self.total
            or self._last_fraction < 0
            or fraction - self._last_fraction >= self._plain_step
        )
        if should_emit:
            self._emit_plain(bounded)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._bar is not None:
            self._bar.close()
            return
        if self.total > 0 and self._last_value < self.total:
            self._emit_plain(self.total)

    def _emit_plain(self, current: int) -> None:
        total = self.total
        fraction = (current / total) if total else 1.0
        width = 24
        filled = min(int(width * fraction), width)
        bar = "#" * filled + "-" * (width - filled)
        elapsed = time.monotonic() - self._start_time
        rate = current / elapsed if elapsed > 0 and current > 0 else 0.0
        remaining = ((total - current) / rate) if rate > 0 and total >= current else 0.0
        print(
            f"{self.desc} [{bar}] {fraction * 100:6.2f}% ({current}/{total} {self.unit}) "
            f"已用 {_format_duration(elapsed)} 预计剩余 {_format_duration(remaining)}",
            flush=True,
        )
        self._last_value = current
        self._last_fraction = fraction
