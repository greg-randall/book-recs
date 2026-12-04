"""The search keys two sites hand to every visitor, collected from their own pages instead of being kept here.

A key is collected with the browser when there is none, or when the site refuses the one we have, and saved with
its address in cache/keys.json (git ignores cache/). Setting both the key and the address under the source in
config.yaml overrides the saved ones. Each source is collected at most once in a run. Keys are never printed.
"""

import json
import threading
import time
from pathlib import Path

import browser
from sources.common import SourceError, log

PATH = Path(__file__).resolve().parent / "cache" / "keys.json"
SITES = {
    # Any book page asks Goodreads' API for data as it loads.
    "goodreads": {"key": "api_key", "url": "url", "page": "https://www.goodreads.com/book/show/54493401",
                  "type_into": None, "header": "x-api-key",
                  "host": lambda host: ".appsync-api." in host and host.endswith(".amazonaws.com")},
    # The search request is only made once something is typed in the home page's search box.
    "whatshouldireadnext": {"key": "typesense_key", "url": "typesense_url",
                            "page": "https://www.whatshouldireadnext.com/", "type_into": "input.h-srch-input",
                            "header": "x-typesense-api-key", "host": lambda host: host.endswith(".typesense.net")},
}
_collected: dict[str, dict | str] = {}  # this run, by source: what was collected, or why it could not be
_file = threading.Lock()  # sources run in threads and share the file


def with_key(source: str, settings: dict, request):
    """`request(url, key)`, collecting a key first if there is none, and once more if the site refuses ours."""
    current = _current(source, settings) or _collect(source, settings)
    try:
        return request(current["url"], current["key"])
    except SourceError as error:
        if not _refused(error):
            raise
        log(f"{error}\n{source}: the saved key or address no longer works; collecting a new one.")
        try:
            new = _collect(source, settings, instead_of=current)
        except SourceError as failure:
            raise SourceError(f"{error}\n{failure}", error.status) from None
    try:
        return request(new["url"], new["key"])
    except SourceError as error:
        if not _refused(error):
            raise
        raise SourceError(f"{error}\n{source}: a newly collected key failed too. {_by_hand(source)}",
                          error.status) from None


def _refused(error: SourceError) -> bool:
    """Whether a new key or address could help. A slow or failing server is not a reason to collect one."""
    return error.status in (401, 403, 404) or error.unreachable


def _current(source: str, settings: dict) -> dict | None:
    """What was collected in this run, else config.yaml's override, else the saved key. None if there is none."""
    if isinstance(_collected.get(source), dict):
        return _collected[source]
    site = SITES.get(source, {})
    if settings.get(site.get("key")) and settings.get(site.get("url")):
        return {"key": settings[site["key"]], "url": settings[site["url"]]}
    return _saved().get(source)


def _saved() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        log(f"sitekeys: could not read {PATH}, so keys will be collected again: {error}")
        return {}


def _collect(source: str, settings: dict, instead_of: dict | None = None) -> dict:
    """A key and address from the site's page, saved. A SourceError says why not; the old ones are then kept."""
    earlier = _collected.get(source)
    if isinstance(earlier, str):
        raise SourceError(earlier)
    if earlier is not None:
        if instead_of is None or earlier["key"] != instead_of["key"] or earlier["url"] != instead_of["url"]:
            return earlier
        raise SourceError(f"{source}: a key was already collected in this run. {_by_hand(source)}")
    site = SITES[source]
    log(f"{source}: collecting a search key from {site['page']} in the browser, this may take a while...")
    started = time.monotonic()
    try:
        url, key = browser.capture_header(site["page"], site["header"], site["host"], site["type_into"],
                                          settings.get("headless", True))
    except Exception as error:  # the browser raises many kinds
        _collected[source] = (f"{source}: could not collect a key: {type(error).__name__}: {error}. "
                              f"{_by_hand(source)}")
        raise SourceError(_collected[source]) from None
    found = {"key": key, "url": url, "collected": int(time.time())}
    log(f"{source}: collected a key in {time.monotonic() - started:.1f}s.")
    with _file:
        everything = {**_saved(), source: found}
        PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(everything, indent=2), encoding="utf-8")
        temporary.replace(PATH)
    _collected[source] = found
    return found


def _by_hand(source: str) -> str:
    site = SITES[source]
    return (f"To set one by hand, add both {site['key']} and {site['url']} under {source}: in config.yaml, copied "
            f"from your browser's developer tools (network tab) while using the site.")
