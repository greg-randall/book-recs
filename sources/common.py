"""What every source shares: settings, a paced HTTP client and the command line."""

import argparse
import json
import re
import sys
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, quote_plus, urlencode

import curl_cffi
import curl_cffi.requests
import langcodes
import requests
import yaml
from dotenv import dotenv_values

import browser
import replies
from book import SimilarResult, pick_seed

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"
RAW_DIR = Path(__file__).resolve().parent.parent / "scratch" / "raw"
PAGE_CACHE = Path(__file__).resolve().parent.parent / "cache" / "pages"
# CurlError is the base of every curl_cffi.requests exception.
REQUEST_ERRORS = (requests.RequestException, curl_cffi.CurlError)
HEADER_REMOVED = "<header value removed>"
SECRET_HEADERS = {"authorization", "x-api-key", "x-typesense-api-key"}


class SourceError(RuntimeError):
    """A source could not be reached, or did not give a usable answer."""

    def __init__(self, message: str, status: int | None = None, unreachable: bool = False):
        super().__init__(message)
        self.status = status  # the HTTP status, when the site answered with a failure
        self.unreachable = unreachable  # there is no server at the address


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def load_config(path: Path | None = None) -> dict:
    with open(path or CONFIG_PATH, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _header_forms(name: str, value) -> set[str]:
    """The ways one header value could turn up in a response or an error message."""
    text = value.decode("latin-1") if isinstance(value, bytes) else str(value)
    secrets = {text, text.strip()}
    if name.lower() == "authorization" and text.split():
        secrets.add(text.split()[-1])  # the token without "Bearer"
    escaped = {repr(s)[1:-1] for s in secrets} | {repr(s.encode())[2:-1] for s in secrets}
    return (secrets | escaped) - {""}


def make_session(settings: dict):
    """A browser-impersonating curl_cffi session, or a plain requests session with our own user-agent."""
    if settings.get("impersonate"):
        return curl_cffi.requests.Session(impersonate=settings["impersonate"])
    session = requests.Session()
    if settings.get("user_agent"):
        session.headers["user-agent"] = settings["user_agent"]
    return session


def read_token(source: str, env_path: Path, variable: str) -> str:
    """The API token in `variable` of the .env file, without quotes, spaces or a leading "Bearer"."""
    value = dotenv_values(env_path, interpolate=False, encoding="utf-8-sig").get(variable) or ""
    token = re.sub(r"^bearer(\s+|$)", "", value.strip(), flags=re.IGNORECASE).strip()
    if not token:
        raise SourceError(f"{source} has no token: set {variable} in the .env file ({env_path})")
    return token


def save_raw(source: str, name: str, body: str) -> Path:
    """Keep a response as it arrived, under scratch/raw/<source>/, so it can be inspected afterwards."""
    folder = RAW_DIR / source
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", name)
    path = folder / f"{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 10**9:09d}_{safe}.txt"
    path.write_text(body, encoding="utf-8")
    return path


def unexpected(source: str, name: str, body) -> SourceError:
    """For a reply that isn't what we expect: save it whole, and say where, instead of printing it all."""
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, indent=1)
    return SourceError(f"{source} unexpected response, saved to {save_raw(source, name, text)}")


@lru_cache(maxsize=1)
def _language_aliases() -> dict:
    aliases = load_config().get("language_aliases") or {}
    return {str(k).casefold(): v for k, v in aliases.items()}


def language_code(source: str, value: str | None) -> str | None:
    """A language as a standard code ('English' and 'english' both give 'en'). `language_aliases` in config.yaml
    settles odd values. One that can't be recognised is kept as it came, and printed."""
    text = squash(value)
    if not text:
        return None
    if text.casefold() in _language_aliases():
        return _language_aliases()[text.casefold()]
    if len(text) == 2 and langcodes.Language.get(text).is_valid():
        return text.lower()
    try:
        return langcodes.find(text).language
    except LookupError:
        log(f"{source}: language '{text}' not recognised, kept as is; add it to language_aliases in config.yaml.")
        return text


def _no_such_server(error: Exception) -> bool:
    """Whether the address's name could not be looked up, by either request library."""
    return (isinstance(error, curl_cffi.requests.exceptions.DNSError)
            or any(text in str(error) for text in ("NameResolutionError", "Failed to resolve")))


class Client:
    """Requests to one source, at least `delay_seconds` apart. Every failure is a SourceError.

    Headers carry keys and tokens, so their values are kept out of every SourceError and its traceback.
    """

    # When the last request to each source finished. Shared, so a second client for a source still waits.
    _last_request: dict[str, float] = {}

    def __init__(self, name: str, settings: dict, timeout: int = 60, session=None):
        self.name = name
        self.delay = settings["delay_seconds"]
        self.browser = settings.get("fetch") == "browser"  # how get_text loads pages
        self.headless = settings.get("headless", True)
        self.timeout = timeout
        self.cache_days = settings.get("cache_days")  # how long a saved reply is used; None: nothing is saved
        self.session = session if session is not None else make_session(settings)

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> dict:
        return self._json("GET", url, params=params, headers=headers)

    def post_json(self, url: str, body: dict, headers: dict | None = None) -> dict:
        return self._json("POST", url, json=body, headers=headers)

    def get_text(self, url: str, params: dict | None = None, headers: dict | None = None,
                 wait_for: str | None = None) -> str:
        """A page's text. With `fetch: browser` it is loaded in Camoufox (which sends its own headers, and waits
        for the CSS selector `wait_for`), and a page saved in cache/pages/ is used while it is young enough."""
        if not self.browser:
            saved = self._saved("GET", url, params, None)
            if saved is not None:
                return saved
            response = self._send("GET", url, params=params, headers=headers)
            self._keep("GET", url, params, None, response.text, headers)
            return response.text
        if params:
            url = f"{url}?{urlencode(params)}"
        cache_dir = PAGE_CACHE / self.name
        age = 0 if replies.FRESH else self.cache_days  # None: a saved page never expires
        fresh = browser.saved_page(url, cache_dir, age) is None
        if fresh:
            self._pause()
        (replies.asked if fresh else replies.reused)[self.name] += 1
        options = {} if age is None else {"max_age_days": age}
        try:
            return browser.fetch_page(url, wait_for, cache_dir, self.headless, self.timeout, **options)
        except browser.BrowserError as error:
            raise SourceError(f"{self.name}: {error}") from None
        finally:
            if fresh:
                self._last_request[self.name] = time.monotonic()

    def _json(self, method: str, url: str, **kwargs) -> dict:
        params, body, headers = kwargs.get("params"), kwargs.get("json"), kwargs.get("headers")
        saved = self._saved(method, url, params, body)
        if saved is not None:
            return json.loads(saved)
        response = self._send(method, url, **kwargs)
        try:
            found = response.json()
        except ValueError:
            path = save_raw(self.name, "not_json", self._redact(response.text, kwargs.get("headers")))
            message = f"{self.name} HTTP {response.status_code}: response is not JSON, saved to {path}"
            raise SourceError(message) from None
        if self.cache_days is not None:
            self._keep(method, url, params, body, response.text, headers)
        return found

    def _saved(self, method: str, url: str, params: dict | None, body) -> str | None:
        """The text of a saved reply to this request that is young enough to use."""
        if self.cache_days is None or replies.FRESH:
            return None
        found = replies.newest(self.name, replies.digest(method, url, params, body), self.cache_days)
        if not found:
            return None
        path, age = found
        log(f"{self.name}: using the reply saved {age:.1f} days ago ({path})")
        replies.reused[self.name] += 1
        return path.read_text(encoding="utf-8")

    def _keep(self, method: str, url: str, params: dict | None, body, text: str, headers: dict | None) -> None:
        """Save a good reply: JSON that reports no error. Keys and tokens are taken out of it."""
        if self.cache_days is None:
            return
        try:
            found = json.loads(text)
        except ValueError:
            return
        if isinstance(found, dict) and any(found.get(k) for k in ("error", "errors", "Error")):
            return
        secrets = set()
        for name, value in (headers or {}).items():
            if name.lower() in SECRET_HEADERS:
                secrets |= _header_forms(name, value)
        for name, value in (params or {}).items():
            if name.lower() in replies.SECRET_PARAMS:
                secrets |= {str(value), quote(str(value), safe=""), quote_plus(str(value))}
        for secret in sorted(filter(None, secrets), key=len, reverse=True):
            text = text.replace(secret, HEADER_REMOVED)
        replies.save(self.name, replies.label(url, params, body), replies.digest(method, url, params, body), text)

    def _send(self, method: str, url: str, **kwargs):
        """The response to one request, if its status is a success."""
        self._pause()
        replies.asked[self.name] += 1
        headers = kwargs.get("headers")
        # `from None` below: the library's own exception can quote a header value.
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.exceptions.InvalidHeader as error:
            raise self._unsendable(error) from None
        except REQUEST_ERRORS as error:
            failure = self._error(f"request failed: {error}", headers)
            failure.unreachable = _no_such_server(error)
            raise failure from None
        except ValueError as error:  # includes UnicodeEncodeError
            raise self._unsendable(error) from None
        finally:
            self._last_request[self.name] = time.monotonic()
        status, text = response.status_code, response.text
        if status == 401:
            failure = self._error(f"HTTP 401: credentials rejected, check the {self.name} key or token "
                                  f"settings in config.yaml or .env. Response: {text}", headers)
        elif not 200 <= status < 300:
            failure = self._error(f"HTTP {status}: {text}", headers)
        else:
            return response
        failure.status = status
        raise failure

    def _unsendable(self, error: Exception) -> SourceError:
        """A fixed message, because the library's text can hold part or all of a header value."""
        return SourceError(f"{self.name} request could not be sent ({type(error).__name__}): probably a malformed "
                           f"header, key or token, such as a stray newline or a character outside latin-1. "
                           f"Check the {self.name} key or token in config.yaml or .env. "
                           f"The library's message is withheld because it can contain the token.")

    def _error(self, message: str, headers: dict | None) -> SourceError:
        """A SourceError with the values of this request's and the session's headers taken out of `message`."""
        return SourceError(f"{self.name} {self._redact(message, headers)}")

    def _redact(self, message: str, headers: dict | None) -> str:
        defaults = requests.utils.default_headers()
        sent = list((headers or {}).items())
        sent += [(k, v) for k, v in getattr(self.session, "headers", {}).items() if defaults.get(k) != v]
        forms = set().union(*(_header_forms(k, v) for k, v in sent if v is not None))
        for form in sorted(forms, key=len, reverse=True):
            message = message.replace(form, HEADER_REMOVED)
        return message

    def _pause(self) -> None:
        last = self._last_request.get(self.name)
        if last is None:
            return
        wait = last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)


def connect(source: str, client, load, new_client) -> tuple[dict, "Client"]:
    """The source's settings, and the given client or a new one. `load` reads the config; `new_client` builds."""
    config = load()
    settings = config[source]
    if config.get("cache_days") is not None:
        settings = {**settings, "cache_days": config["cache_days"]}
    if client is None:
        client = new_client(source, settings, config["timeout_seconds"])
    return settings, client


def similar_via_search(source: str, title: str, author: str | None, client, connect, search,
                       similar_to) -> SimilarResult:
    """A source's `similar`: search, take the first candidate by `author`, and return the books similar to it.

    `connect`, `search` and `similar_to` are the source's own; the two lookups share one client.
    """
    asked = {"title": title, "author": author}
    try:
        _, client = connect(client)
    except Exception as error:  # a source reports its failures in the result
        return _failed(source, asked, describe(source, error))
    found = search(title, author, client=client)
    seed = pick_seed(found.results, author, title)
    if seed is None:
        problems = [found.error] if found.error else []
        if found.results:
            problems.append(f"{source}: none of the {len(found.results)} search results is by {author}")
        elif not found.error:
            problems.append(f"{source}: no search results for this book")
        return _failed(source, asked, "; ".join(problems))
    result = similar_to(seed.id, seed, client=client)
    result.asked = asked
    if found.error:
        result.error = "; ".join(filter(None, [f"search: {found.error}", result.error]))
    return result


def _failed(source: str, asked: dict, error: str) -> SimilarResult:
    log(f"{source}: {error}")
    return SimilarResult(source=source, asked=asked, error=error)


def get_page(source: str, client: "Client", url: str, params: dict | None = None,
             headers: dict | None = None, wait_for: str | None = None) -> str:
    """The text of a web page. A Cloudflare check is reported briefly, and we don't try to get around it."""
    try:
        return client.get_text(url, params, headers, wait_for)
    except SourceError as error:
        message = str(error)
        if ("HTTP 403" in message or "HTTP 503" in message) and "cloudflare" in message.lower():
            raise SourceError(f"{source}: blocked by Cloudflare's bot check on {url}; open it in your browser. "
                              f"Full response saved to {save_raw(source, 'blocked', message)}") from None
        raise


def apply_cap(source: str, result: SimilarResult, cap: int | None) -> None:
    """Cut the list to `cap` (the source's max_similar), saying so in the result and on stderr."""
    if cap is not None and len(result.results) > cap:
        log(f"{source}: max_similar={cap} in config.yaml cut the list from {len(result.results)} books.")
        del result.results[cap:]
        result.limited_by_config = True


def squash(text: str | None) -> str:
    """Collapse runs of whitespace (Goodreads has names like 'Josh  Silver')."""
    return " ".join((text or "").split())


def describe(source: str, error: Exception) -> str:
    return str(error) if isinstance(error, SourceError) else f"{source}: {type(error).__name__}: {error}"


def error_text(problems: list[str], answered: bool, count: int) -> str | None:
    """The `error` field. Once the site has answered, a problem means the list may be missing books."""
    if not problems:
        return None
    note = f" (the list is incomplete: {count} results were kept)" if answered else ""
    return "; ".join(problems) + note


class Run:
    """What one lookup has run into so far. See `reporting`."""

    def __init__(self):
        self.problems: list[str] = []
        self.answered = False  # set once the site has given a usable reply
        self.secrets: set[str] = set()  # keys and tokens to keep out of the error text


@contextmanager
def reporting(result):
    """A source reports its failures in the result: wrap the body of `search` and `similar_to` in this.

    Whatever is raised inside, and whatever is added to `run.problems`, ends up in `result.error`, which is also
    printed. Secrets in `run.secrets` are taken out of it.
    """
    run = Run()
    try:
        yield run
    except Exception as error:  # one source failing must not stop the others
        run.problems.append(describe(result.source, error))
    result.error = error_text(run.problems, run.answered, len(result.results))
    if result.error:
        for secret in run.secrets:
            for form in (secret, quote(secret, safe=""), quote_plus(secret)):
                result.error = result.error.replace(form, HEADER_REMOVED)
        log(f"{result.source}: {result.error}")


def unreadable(source: str, entry, error: Exception) -> str:
    """The problem text for an entry a source sent that can't be made into a book."""
    return f"{source} sent an entry that could not be read ({error}): {json.dumps(entry, ensure_ascii=False)}"


def add_books(source: str, entries: list, make, books: list, problems: list[str]) -> None:
    """Append `make(entry, rank)` for each entry. `make` may return None to add nothing for an entry; one it
    can't read is quoted in `problems`."""
    for entry in entries:
        try:
            book = make(entry, len(books) + 1)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            problems.append(unreadable(source, entry, error))
            continue
        if book is not None:
            books.append(book)


def cli(module, argv: list[str] | None = None) -> int:
    """Run one source module from the command line, printing its result as JSON. Returns the exit status."""
    parser = argparse.ArgumentParser(description=module.__doc__)
    parser.add_argument("title", nargs="*", help="book title")
    parser.add_argument("-a", "--author", help="author name, to narrow the search")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--search", action="store_true", help="only search, and print the candidate books")
    mode.add_argument("--id", help="print books similar to the book with this id in this source")
    parser.add_argument("--fresh", action="store_true", help="ask the site again instead of using saved replies")
    args = parser.parse_args(argv)
    replies.FRESH = args.fresh
    title = " ".join(args.title).strip()
    if args.id is None and not title:
        parser.error("give a book title, or --id")
    if args.id is not None and (title or args.author):
        parser.error("--id names the book, so leave out the title and --author")

    try:
        if args.id is not None:
            result = module.similar_to(args.id)
        elif args.search:
            result = module.search(title, args.author)
        else:
            result = module.similar(title, args.author)
    except (SourceError, *REQUEST_ERRORS) as error:
        log(f"Error: {error}")
        return 1
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 1 if result.error else 0
