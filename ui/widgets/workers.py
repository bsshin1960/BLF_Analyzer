"""Generic QThread worker for non-blocking BLF loading, correlation, and AI calls."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal


class TaskWorker(QThread):
    """Runs a callable in a background QThread with progress and error signals."""

    progress = Signal(int, str)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[..., Any], *args: Any, pass_progress: bool = False, **kwargs: Any):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._pass_progress = pass_progress

    def run(self) -> None:
        try:
            if self._pass_progress:
                self._kwargs["progress_cb"] = lambda pct, msg: self.progress.emit(int(pct), str(msg))
            result = self._fn(*self._args, **self._kwargs)
            self.finished_ok.emit(result)
        except Exception as exc:
            detail = f"{exc}\n\n{traceback.format_exc(limit=4)}"
            self.failed.emit(detail)
