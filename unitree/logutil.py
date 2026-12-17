"""Logging + stage metrics. Row counts and runtimes are written to reports/pipeline.json
so the README generator can quote them (nothing is typed by hand)."""
from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager

from .config import REPORTS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("unitree")
_FILE = REPORTS / "pipeline.json"


def _load() -> dict:
    return json.loads(_FILE.read_text()) if _FILE.exists() else {}


def record(stage: str, **metrics) -> None:
    data = _load()
    data.setdefault(stage, {}).update(metrics)
    _FILE.write_text(json.dumps(data, indent=2, sort_keys=True))


@contextmanager
def stage(name: str):
    """Time a pipeline stage; the caller adds row counts with record()."""
    t0 = time.perf_counter()
    log.info("stage start: %s", name)
    try:
        yield
    finally:
        dt = round(time.perf_counter() - t0, 2)
        record(name, runtime_s=dt)
        log.info("stage done: %s (%.2fs)", name, dt)
