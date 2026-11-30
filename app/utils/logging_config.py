import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config.settings import get_settings

FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def setup_logging() -> None:
    s = get_settings()
    root = logging.getLogger()
    if getattr(root, "_banking_configured", False):
        return
    root.setLevel(s.log_level.upper())
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter(FORMAT))
    root.addHandler(console)
    try:
        Path(s.log_file).parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(s.log_file, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(logging.Formatter(FORMAT))
        root.addHandler(fh)
    except OSError as exc:  # pragma: no cover
        root.warning("File logging disabled: %s", exc)
    root._banking_configured = True  # type: ignore[attr-defined]
    # never let third-party libs log request bodies / secrets at DEBUG
    for noisy in ("httpx", "httpcore", "urllib3", "mysql.connector"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
