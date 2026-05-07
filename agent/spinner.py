"""
spinner.py
A simple terminal spinner that runs in a background thread.

Usage:
    with Spinner("Loading…"):
        do_slow_work()
"""

from __future__ import annotations

import itertools
import sys
import threading


class Spinner:
    _FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
    _INTERVAL = 0.1  # seconds between frames

    def __init__(self, message: str = "") -> None:
        self._message = message
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._spin, daemon=True)

    def _spin(self) -> None:
        for frame in itertools.cycle(self._FRAMES):
            if self._stop_event.is_set():
                break
            sys.stdout.write(f"\r{frame}  {self._message}")
            sys.stdout.flush()
            self._stop_event.wait(self._INTERVAL)

    def update(self, message: str) -> None:
        """Change the spinner message while it is running."""
        self._message = message

    def __enter__(self) -> "Spinner":
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop_event.set()
        self._thread.join()
        # Clear the spinner line — use a generous width to cover long messages
        sys.stdout.write(f"\r{' ' * 120}\r")
        sys.stdout.flush()
