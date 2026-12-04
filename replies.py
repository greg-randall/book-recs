"""Saved replies from the sites, as plain files, so a repeated request needn't be sent again.

A file is named <label>_<hash>_<unix time>.json. The hash covers the method, address, parameters and body, never
headers, keys or tokens. The newest file for a hash is used while it is young enough. Nothing is ever overwritten
or deleted. Browser pages are saved the same way by browser.py.
"""

import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

CACHE = Path(__file__).resolve().parent / "cache" / "replies"
# Parameter names whose values are keys: they are left out of the hash and the file name.
SECRET_PARAMS = {"k", "key", "api_key", "apikey", "token", "access_token"}
FRESH = False  # True: ask the sites again, and save what they say
reused: Counter = Counter()  # saved replies used, by source
asked: Counter = Counter()  # requests actually sent, by source


def _public(params: dict | None) -> dict:
    return {k: v for k, v in (params or {}).items() if k.lower() not in SECRET_PARAMS}


def digest(method: str, url: str, params: dict | None, body) -> str:
    what = json.dumps([method, url, _public(params), body], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(what.encode()).hexdigest()[:16]


def label(url: str, params: dict | None, body) -> str:
    """A few readable words for the file name. Only for finding files by eye: the hash tells requests apart."""
    values = list(_public(params).values())
    if isinstance(body, dict):
        values += list((body.get("variables") or {}).values())
    words = " ".join([urlsplit(url).path, *(str(v) for v in values if isinstance(v, (str, int)))])
    return re.sub(r"[^A-Za-z0-9]+", "_", words).strip("_")[:60] or "reply"


def newest(source: str, key: str, max_age_days: float) -> tuple[Path, float] | None:
    """The newest saved reply for this request and its age in days, if it is younger than `max_age_days`."""
    found = []
    for path in (CACHE / source).glob(f"*_{key}_*.json"):
        when = path.stem.rsplit("_", 1)[1]
        if when.isdigit():
            found.append((int(when), path))
    if not found:
        return None
    when, path = max(found)
    age = (time.time() - when) / 86400
    return (path, age) if age < max_age_days else None


def save(source: str, name: str, key: str, text: str) -> Path:
    folder = CACHE / source
    folder.mkdir(parents=True, exist_ok=True)
    when = int(time.time())
    while (path := folder / f"{name}_{key}_{when}.json").exists():
        when += 1
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return path
