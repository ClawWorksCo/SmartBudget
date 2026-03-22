"""File watcher for incoming receipt images.

Detects new images in the incoming directory and reports them.
The AI agent handles the actual vision extraction.
"""
from __future__ import annotations

import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from watchdog.events import FileSystemEventHandler, FileCreatedEvent
from watchdog.observers import Observer

from smartbudget.config.models import SmartBudgetSettings

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def list_pending(settings: SmartBudgetSettings) -> list[Path]:
    """List all pending receipt images in the incoming directory."""
    incoming = settings.incoming_path
    if not incoming.exists():
        return []
    return sorted(
        p for p in incoming.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )


def archive_file(path: Path, settings: SmartBudgetSettings, date: datetime | None = None) -> Path:
    """Move a processed file to archive/YYYY-MM/."""
    date = date or datetime.now()
    dest_dir = settings.archive_path / date.strftime("%Y-%m")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    if dest.exists():
        dest = dest_dir / f"{path.stem}_{int(time.time())}{path.suffix}"
    shutil.move(str(path), str(dest))
    return dest


def fail_file(path: Path, settings: SmartBudgetSettings) -> Path:
    """Move an unparseable file to failed/."""
    dest_dir = settings.failed_path
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    if dest.exists():
        dest = dest_dir / f"{path.stem}_{int(time.time())}{path.suffix}"
    shutil.move(str(path), str(dest))
    return dest


class ReceiptHandler(FileSystemEventHandler):
    """Handle new files in the incoming directory — prints paths for the agent."""

    def __init__(self, settings: SmartBudgetSettings):
        self.settings = settings
        self._pending: dict[str, float] = {}
        self._lock = threading.Lock()

    def on_created(self, event: FileCreatedEvent):
        if event.is_directory:
            return
        path = Path(event.src_path)
        if path.suffix.lower() not in IMAGE_EXTENSIONS:
            return
        with self._lock:
            self._pending[str(path)] = time.time()

    def process_pending(self) -> list[Path]:
        """Return files that have been stable for debounce_seconds."""
        now = time.time()
        debounce = self.settings.watch.debounce_seconds
        with self._lock:
            ready = [p for p, t in self._pending.items() if now - t >= debounce]
            for path_str in ready:
                del self._pending[path_str]
        return [Path(p) for p in ready]


def start_watcher(settings: SmartBudgetSettings, callback=None):
    """Start watching the incoming directory. Blocks until Ctrl+C.

    If callback is provided, calls callback(path) for each new image.
    Otherwise prints the path to stdout.
    """
    watch_dir = settings.incoming_path
    watch_dir.mkdir(parents=True, exist_ok=True)

    handler = ReceiptHandler(settings)
    observer = Observer()
    observer.schedule(handler, str(watch_dir), recursive=False)
    observer.start()

    try:
        while True:
            for path in handler.process_pending():
                if callback:
                    callback(path)
                else:
                    print(f"NEW_RECEIPT:{path}")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
