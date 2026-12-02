import logging
import os
import time
from logging.handlers import RotatingFileHandler

from .paths import DATA_DIR


_logger = logging.getLogger("desk_light.diagnostics")
_logger.propagate = False
_MAX_BYTES = 256 * 1024
_BACKUPS = 2
_RETENTION_SECONDS = 14 * 24 * 60 * 60


class _LocalLogHandler(RotatingFileHandler):
    def handleError(self, record):
        # A full or read-only disk must not interfere with controlling the light.
        pass


def start_diagnostics(root=DATA_DIR):
    if _logger.handlers or os.environ.get("DESKLIGHT_DISABLE_DIAGNOSTICS") == "1":
        return
    folder = root / "logs"
    path = folder / "desk-light.log"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - _RETENTION_SECONDS
        for candidate in (path, *(path.with_suffix(f".log.{i}") for i in range(1, _BACKUPS + 1))):
            try:
                if candidate.stat().st_mtime < cutoff:
                    candidate.unlink()
            except OSError:
                pass
        handler = _LocalLogHandler(path, maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8", delay=True)
    except OSError:
        return
    formatter = logging.Formatter("%(asctime)sZ %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    _logger.addHandler(handler)
    _logger.setLevel(logging.INFO)


def record(event, error=None):
    # Callers pass fixed event names and typed errors. Never write error messages or input data.
    if error is None:
        _logger.info("%s", event)
    else:
        _logger.info("%s error=%s", event, type(error).__name__)
