"""Books similar to a given book according to TasteDive (its API, with your key from .env).

It has no search of its own: one request names what it matched and lists what is similar. It gave no authors in the
responses seen, so resolve.py can only match it to a book by title.
"""

import json
import re
import sys
from pathlib import Path

from book import Book, SearchResult, SimilarResult
from sources.common import (HEADER_REMOVED, Client, SourceError, add_books, apply_cap, cli, connect, load_config, log,
                            read_token, reporting, similar_via_search, squash, unexpected)

NAME = "tastedive"
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """What TasteDive takes this title to be. The author is not sent, and none comes back."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        key = read_token(NAME, ENV_PATH, settings["token_variable"])
        run.secrets.add(key)
        log(f"{NAME}: asking what '{title}' is, this may take a while...")
        matched, _ = _ask(client, settings, key, title)
        run.answered = True
        _add_books(matched, result.results, run.problems)
        log(f"{NAME}: search gave {len(result.results)} candidates.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """The books TasteDive lists as similar to the one with this name (its names are its ids)."""
    result = SimilarResult(source=NAME, matched=matched or Book(rank=1, id=book_id, title=book_id, authors=[]),
                           matched_on_title_only=True)
    with reporting(result) as run:
        settings, client = _connect(client)
        key = read_token(NAME, ENV_PATH, settings["token_variable"])
        run.secrets.add(key)
        log(f"{NAME}: fetching books like '{book_id}', this may take a while...")
        found, similar_books = _ask(client, settings, key, book_id)
        run.answered = True
        if not found:
            run.problems.append(f"{NAME} did not recognise '{book_id}'")
        elif matched is None:
            first = []
            _add_books(found[:1], first, run.problems)
            if first:
                result.matched = first[0]
        _add_books(similar_books, result.results, run.problems)
        asked_for = settings["similar_results"]
        if asked_for is not None and len(similar_books) >= asked_for:
            log(f"{NAME}: that is as many as similar_results={asked_for} in config.yaml asks for; there may be more.")
        apply_cap(NAME, result, settings["max_similar"])
        log(f"{NAME}: got {len(result.results)} similar books.")
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take what TasteDive matched, and return the books similar to it. An author can't be checked."""
    if author:
        log(f"{NAME}: it gives no authors, so '{author}' can't be checked.")
    return similar_via_search(NAME, title, None, client, _connect, search, similar_to)


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _ask(client: Client, settings: dict, key: str, title: str) -> tuple[list, list]:
    """One request: the items TasteDive matched, and the items similar to them."""
    params = {"q": f"book:{_query_name(title)}", "type": "book", "info": 1, "k": key}
    if settings["similar_results"] is not None:
        params["limit"] = settings["similar_results"]
    data = client.get_json(settings["url"], params=params)
    # The documentation capitalises these names; the real responses (2026-12-03) did not.
    similar_part = _get(data, "similar")
    if _get(data, "error") is None and isinstance(similar_part, dict):
        found, similar_books = _get(similar_part, "info"), _get(similar_part, "results")
        if isinstance(found, list) and isinstance(similar_books, list):
            return found, similar_books
    said = _get(data, "error")
    reason = f" (it says: {said})" if said is not None else ""
    raise SourceError(f"{unexpected(NAME, 'response', json.dumps(data).replace(key, HEADER_REMOVED))}{reason}")


def _query_name(name: str) -> str:
    """The name as it can be sent. A colon gets the request refused and a comma starts a second book, and neither
    quotes nor backslashes prevent it (tried 2026-12-03). TasteDive still recognises the book without them."""
    return squash(re.sub(r"[:,]", " ", name))


def _get(data, name: str):
    if not isinstance(data, dict):
        return None
    return data[name] if name in data else data.get(name.capitalize())


def _add_books(items: list, books: list[Book], problems: list[str]) -> None:
    """A Book for each item, in order."""
    def make(item, rank):
        name = squash(str(_get(item, "name") or ""))
        if not name:
            raise ValueError("no name")
        return Book(rank=rank, id=name, title=name, authors=[],
                    description=_get(item, "description") or item.get("wTeaser") or None, raw=item)

    add_books(NAME, items, make, books, problems)


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
