"""Publish retained displays without sharing temporary files between requests."""
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from app.expanded import clean

_locks = {}
_published = {}
_guard = threading.Lock()


def publish(path, result):
    path = Path(path)
    with _guard:
        lock = _locks.setdefault(path, threading.Lock())
    with lock:
        # One write per cached result; do not repeatedly rewrite 500 KB on GET.
        if _published.get(path) is result:
            return
        temporary = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.stem + "-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(clean(result), handle, ensure_ascii=False, allow_nan=False)
            for attempt in range(3):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.02 * (attempt + 1))
            _published[path] = result
        except OSError:
            logging.warning("Could not update retained display %s", path.name, exc_info=True)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    logging.debug('Temporary display file is still in use', exc_info=True)
