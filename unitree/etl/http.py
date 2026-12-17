"""HTTP helper: on-disk raw cache + exponential backoff. Raw responses are cached so the
pipeline is rerunnable without re-hitting the source."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

from ..logutil import log

UA = "UniTree-v2/0.1 (student portfolio project)"


def _key(url: str, params, body) -> str:
    return hashlib.sha256(json.dumps([url, params, body], sort_keys=True).encode()).hexdigest()[:20]


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=1, max=30), reraise=True)
def _do(method, url, **kw):
    r = requests.request(method, url, timeout=120, **kw)
    if r.status_code in (429, 500, 502, 503, 504):
        raise requests.HTTPError(f"retryable {r.status_code}", response=r)
    r.raise_for_status()
    return r


def cached_json(cache_dir: Path, url: str, *, method="GET", params=None, body=None, headers=None,
                refresh=False):
    """Return parsed JSON, using cache_dir/<hash>.json when present."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    f = cache_dir / f"{_key(url, params, body)}.json"
    if f.exists() and not refresh:
        return json.loads(f.read_text())
    h = {"User-Agent": UA, **(headers or {})}
    r = _do(method, url, params=params, json=body, headers=h)
    f.write_text(r.text)
    log.info("fetched %s (%d bytes)", url, len(r.content))
    return r.json()


def cached_file(path: Path, url: str, refresh=False) -> Path:
    if path.exists() and not refresh:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    r = _do("GET", url, headers={"User-Agent": UA})
    path.write_bytes(r.content)
    log.info("downloaded %s -> %s", url, path)
    return path
