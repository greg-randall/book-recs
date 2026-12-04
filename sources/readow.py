"""Books similar to a given book according to readow.ai (the endpoints its web page uses; no account or key)."""

import json
import sys

from book import Book, SearchResult, SimilarResult
from sources.common import (Client, SourceError, add_books, apply_cap, cli, connect, language_code, load_config, log,
                            reporting, similar_via_search, squash, unexpected)

NAME = "readow"
NO_ISBN = "XXXXXXXXXY"  # placeholder readow uses when it has no ISBN


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate books for this title, in readow's order. readow's search takes the title only."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        log(f"{NAME}: searching for '{title}', this may take a while...")
        rows = _get(client, settings, "/titles/quick/0", {"tokens": title}, f"search_{title}")
        run.answered = True
        _add_books(rows, result.results, run.problems)
        log(f"{NAME}: search gave {len(rows)} rows, {len(result.results)} distinct books.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """Books similar to the book with this readow workId."""
    given = matched
    result = SimilarResult(source=NAME, matched=given or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        settings, client = _connect(client)
        log(f"{NAME}: fetching similar books, this may take a while...")
        rows = _get(client, settings, "/transformer", {"id": book_id}, f"similar_{book_id}")
        run.answered = True
        _add_books(rows, result.results, run.problems)
        result.available = len(result.results)
        log(f"{NAME}: got {len(rows)} rows, {len(result.results)} distinct similar books.")
        apply_cap(NAME, result, settings["max_similar"])
        if given is None:
            result.matched = _look_up(client, settings, book_id) or result.matched
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the first candidate by `author`, and return the books similar to it."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _look_up(client: Client, settings: dict, work: str) -> Book | None:
    """The book with this workId, to name it when only the id was given. readow has no lookup by id that we know
    of, so this searches for the words in the id and takes the row with that id. Not finding it is no error."""
    words = work.partition("-")[2].replace("-", " ")
    found, problems = [], []
    try:
        _add_books(_get(client, settings, "/titles/quick/0", {"tokens": words}, f"lookup_{work}"), found, problems)
    except SourceError as error:
        log(f"{NAME}: could not look up the title of {work}: {error}")
    book = next((b for b in found if b.id == work), None)
    if book is None:
        log(f"{NAME}: searching for '{words}' did not turn up {work}, so its title is left empty.")
    return book


def _get(client: Client, settings: dict, path: str, params: dict, label: str) -> list:
    """The list of book rows readow answers with."""
    headers = {"Origin": settings["site"], "Referer": settings["site"] + "/"}
    text = client.get_text(settings["url"] + path, params, headers)
    try:
        rows = json.loads(text)
    except ValueError:
        raise unexpected(NAME, label, text) from None
    if not isinstance(rows, list):
        raise unexpected(NAME, label, text)
    return rows


def _add_books(rows: list, books: list[Book], problems: list[str]) -> None:
    """One Book per workId. readow repeats rows, so later rows of a work are kept in its raw["other_rows"]."""
    seen: dict[str, Book] = {}

    def make(row, rank):
        if not row.get("workId") or not squash(row.get("title")):
            raise ValueError("no workId or title")
        work = str(row["workId"])
        if work in seen:
            if row != seen[work].raw and row not in seen[work].raw.get("other_rows", []):
                seen[work].raw = {**seen[work].raw, "other_rows": [*seen[work].raw.get("other_rows", []), row]}
            return None
        isbn = row.get("isbn")
        author = squash(row.get("author"))
        seen[work] = Book(rank=rank, id=work, title=squash(row["title"]), authors=[author] if author else [],
                          language=language_code(NAME, row.get("language")),
                          cover_url=row.get("coverLink") if row.get("hasCover") else None,
                          isbns=[isbn] if isbn and isbn != NO_ISBN else None, raw=row)
        return seen[work]

    add_books(NAME, rows, make, books, problems)


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
