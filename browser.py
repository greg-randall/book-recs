"""Fetch a page with Camoufox (a real browser), for sites that turn away plain requests.

Stands alone, with no imports from this project, so it can be copied elsewhere. Setup once:
    python3 -m pip install camoufox && python3 -m camoufox fetch

    from browser import fetch_page
    html = fetch_page("https://example.com/page", cache_dir=Path("cache/pages/example"))

Or from the command line:  python3 browser.py URL > page.html
"""

import hashlib
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

# Cloudflare marks every challenge response with this header
# (https://developers.cloudflare.com/cloudflare-challenges/challenge-types/challenge-pages/detect-response/).
# The titles catch other checks; LibraryThing's own block page is "LibraryThing | One moment".
CHALLENGE_TITLES = ("just a moment", "performing security verification", "one moment")


class BrowserError(RuntimeError):
    """The page could not be fetched."""


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def cache_path(url: str, cache_dir: Path, when: int | None = None) -> Path:
    """The file for the page at `url` saved at unix time `when`. Safe as a Windows file name, and different for
    different urls. Without `when`, the name used by pages saved before names carried a time."""
    readable = re.sub(r"[^A-Za-z0-9]+", "_", url.split("://", 1)[-1]).strip("_")[:100]  # the hash keeps it unique
    stamp = "" if when is None else f"_{when}"
    return Path(cache_dir) / f"{readable}_{hashlib.sha256(url.encode()).hexdigest()[:16]}{stamp}.html"


def saved_page(url: str, cache_dir: Path, max_age_days: float | None = None) -> Path | None:
    """The newest saved copy of the page, if there is one younger than `max_age_days` (None: any age)."""
    undated = cache_path(url, cache_dir)
    found = [(undated.stat().st_mtime, undated)] if undated.exists() else []
    for path in Path(cache_dir).glob(f"*_{undated.stem.rsplit('_', 1)[1]}_*.html"):
        when = path.stem.rsplit("_", 1)[1]
        if when.isdigit():
            found.append((int(when), path))
    if not found:
        return None
    when, path = max(found)
    return path if max_age_days is None or time.time() - when < max_age_days * 86400 else None


def fetch_page(url: str, wait_for: str | None = None, cache_dir: Path | None = None, headless: bool = True,
               timeout: int = 60, challenge_wait: int = 45, max_age_days: float | None = None) -> str:
    """The HTML of a page as the browser shows it. One attempt: a bot check that doesn't clear raises.

    `wait_for` is a CSS selector that shows the content has arrived. With `cache_dir`, a saved copy younger than
    `max_age_days` (None: any age) is read from disk, and a complete new page is saved beside the old ones. A page
    that never settled, or lacks `wait_for`, is returned but not saved.
    """
    saved = saved_page(url, cache_dir, max_age_days) if cache_dir else None
    if saved:
        log(f"browser: using the saved copy of {url} ({saved})")
        return saved.read_text(encoding="utf-8")
    log(f"browser: loading {url} in Camoufox, this may take a while...")
    started = time.monotonic()
    try:
        content, status, complete = _load(url, wait_for, headless, timeout, challenge_wait)
    except BrowserError:
        raise
    except Exception as error:  # Playwright and Camoufox raise many kinds
        raise BrowserError(f"browser could not load {url}: {type(error).__name__}: {error}") from error
    if status is not None and status >= 400:
        raise BrowserError(f"browser got HTTP {status} for {url}")
    log(f"browser: loaded in {time.monotonic() - started:.1f}s{'' if complete else ', but it looks incomplete'}.")
    if cache_dir and complete:
        new = cache_path(url, cache_dir, int(time.time()))
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text(content, encoding="utf-8")
    return content


def capture_header(page_url: str, header: str, host_matches, type_into: str | None = None, headless: bool = True,
                   timeout: int = 60) -> tuple[str, str]:
    """Load a page and return (address without query, value of `header`) of the first https request it makes to a
    host `host_matches` accepts that carries the header. With `type_into`, a word is typed into that box first.
    The value is never logged."""
    found = []

    def on_request(request):
        parts = urlsplit(request.url)
        if parts.scheme == "https" and host_matches(parts.netloc) and request.headers.get(header):
            found.append((f"https://{parts.netloc}{parts.path}", request.headers[header]))

    with _camoufox(headless) as session:
        page = session.new_page()
        page.on("request", on_request)
        page.goto(page_url, wait_until="domcontentloaded", timeout=timeout * 1000)
        if type_into:
            page.wait_for_selector(type_into, timeout=timeout * 1000)
            page.type(type_into, "dune", delay=120)
        deadline = time.monotonic() + timeout
        while not found:
            if time.monotonic() >= deadline:
                raise BrowserError(f"browser: {page_url} made no request carrying {header} in {timeout}s")
            page.wait_for_timeout(500)
    return found[0]


def _camoufox(headless: bool):
    from camoufox.sync_api import Camoufox  # imported here: heavy, and only needed when a browser is

    # Claim the operating system we are really on; claiming another makes Camoufox fake more, and warn.
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    return Camoufox(headless=headless, os=system)


def _load(url: str, wait_for: str | None, headless: bool, timeout: int,
          challenge_wait: int) -> tuple[str, int | None, bool]:
    """The page's HTML, the status of its last navigation, and whether it finished loading."""
    latest = {"status": None, "challenged": False}
    with _camoufox(headless) as session:
        page = session.new_page()

        def on_response(response):
            if response.frame == page.main_frame and response.request.is_navigation_request():
                latest["status"] = response.status
                latest["challenged"] = response.headers.get("cf-mitigated", "").lower() == "challenge"

        page.on("response", on_response)
        page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        deadline = time.monotonic() + challenge_wait
        while latest["challenged"] or any(t in page.title().lower() for t in CHALLENGE_TITLES):
            if time.monotonic() >= deadline:
                raise BrowserError(f"browser: a bot check on {url} did not clear in {challenge_wait}s")
            time.sleep(2)
        complete = True
        try:
            page.wait_for_load_state("networkidle", timeout=timeout * 1000)
            if wait_for:
                page.wait_for_selector(wait_for, state="attached", timeout=15000)
        except Exception as error:  # keep what did load
            log(f"browser: {url} did not finish loading: {error}")
            complete = False
        return page.content(), latest["status"], complete


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 browser.py URL")
    try:
        print(fetch_page(sys.argv[1]))
    except BrowserError as error:
        sys.exit(str(error))
