"""Books similar to a given book according to Hardcover (its official GraphQL API, with your personal token)."""

import json
import math
import sys
from pathlib import Path

from book import Book, SearchResult, SimilarResult
from sources.common import (HEADER_REMOVED, Client, SourceError, cli, connect, load_config, log, read_token, reporting,
                            similar_via_search, squash, unexpected, unreadable)

NAME = "hardcover"
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

SEARCH_QUERY = """
query Search($q: String!, $n: Int!) { search(query: $q, query_type: "Book", per_page: $n, page: 1) { results } }
"""

SEED_QUERY = """
query Seed($id: Int!) { books(where: {id: {_eq: $id}}) { id title slug cached_contributors cached_similar_book_ids } }
"""

BOOKS_QUERY = """
query Books($ids: [Int!]) { books(where: {id: {_in: $ids}}) {
  id title slug users_count rating ratings_count cached_contributors
  description release_year cached_tags cached_image cached_featured_series } }
"""


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate books for this title and author: in Hardcover's order."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        token = read_token(NAME, ENV_PATH, settings["token_variable"])
        run.secrets.add(token)
        text = f"{title} {author}" if author else title
        wanted = settings["search_results"]
        log(f"{NAME}: searching for '{text}', this may take a while...")
        found, problem = _query(client, settings, token, SEARCH_QUERY, {"q": text, "n": wanted},
                                ("search", "results", "hits"))
        run.answered = True
        if problem:
            run.problems.append(problem)
        _add_hits(found, result.results, run.problems)
        log(f"{NAME}: search gave {len(result.results)} candidates.")
        if len(found) >= wanted:
            log(f"{NAME}: that is as many as search_results={wanted} in config.yaml asks for; there may be more.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """The books in Hardcover's similar list for the book with this id, in the list's order."""
    given = matched
    result = SimilarResult(source=NAME, matched=given or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        settings, client = _connect(client)
        token = read_token(NAME, ENV_PATH, settings["token_variable"])
        run.secrets.add(token)
        number = _book_number(book_id)
        log(f"{NAME}: fetching book {number} and its similar list, this may take a while...")
        found, problem = _query(client, settings, token, SEED_QUERY, {"id": number}, ("books",))
        if problem:
            run.problems.append(problem)
        seed = next((b for b in found if isinstance(b, dict) and str(b.get("id")) == str(number)), None)
        if seed is None:
            result.matched = given
            others = f", but sent: {json.dumps(found, ensure_ascii=False)}" if found else ""
            raise SourceError(f"{NAME} gave no book with id {number}{others}")
        if given is None:
            try:
                result.matched = _book(seed, 1)
            except (AttributeError, TypeError, ValueError) as error:
                run.problems.append(unreadable(NAME, seed, error))
        ids = _similar_ids(seed)
        run.answered = True
        result.available = len(ids)
        wanted = [i for i in ids if type(i) is int]
        for entry in (i for i in ids if type(i) is not int):
            run.problems.append(f"{NAME} similar list has an entry that is not a book id: {json.dumps(entry)}")
        cap = settings["max_similar"]
        if cap is not None and len(wanted) > cap:
            result.limited_by_config = True
            wanted = wanted[:cap]
            log(f"{NAME}: max_similar={cap} in config.yaml cut the list: keeping the first {cap}, "
                f"the site lists {result.available}.")
        if wanted:
            log(f"{NAME}: fetching {len(wanted)} similar books in one request, this may take a while...")
            found, problem = _query(client, settings, token, BOOKS_QUERY, {"ids": wanted}, ("books",))
            if problem:
                run.problems.append(problem)
            _add_in_order(wanted, found, result.results, run.problems)
        log(f"{NAME}: got {len(result.results)} similar books, the site lists {result.available}.")
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the first candidate by `author`, and return the books similar to it."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _without(value, token: str):
    """`value` (text, or parsed JSON) with the token taken out of every string and key."""
    if isinstance(value, str):
        return value.replace(token, HEADER_REMOVED)
    if isinstance(value, list):
        return [_without(item, token) for item in value]
    if isinstance(value, dict):
        return {_without(k, token): _without(v, token) for k, v in value.items()}
    return value


def _query(client: Client, settings: dict, token: str, query: str, variables: dict,
           path: tuple[str, ...]) -> tuple[list, str | None]:
    """The list found under data.<path> in the answer to one query, and any GraphQL error messages sent with it.

    The token is removed from the whole reply first, so a reply that echoes it cannot reach the output.
    """
    body = client.post_json(settings["url"], {"query": query, "variables": variables},
                            {"authorization": f"Bearer {token}"})
    body = _without(body, token)
    reply = body if isinstance(body, dict) else {}
    problem = None
    if reply.get("errors"):
        errors = reply["errors"] if isinstance(reply["errors"], list) else [reply["errors"]]
        messages = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors)
        problem = f"{NAME} query failed: {messages}"
    found = reply.get("data")
    unused = {}
    for key in path:
        if not isinstance(found, dict):
            found = None
            break
        if key == "hits":  # what else Typesense sends beside the hits is unconfirmed, so show it
            unused = {k: v for k, v in found.items() if k != key}
        found = found.get(key)
    if not isinstance(found, list):
        raise SourceError(problem) if problem else unexpected(NAME, path[0], body)
    if unused:
        log(f"{NAME}: the reply also holds, not used: {json.dumps(unused, ensure_ascii=False)}")
    return found, problem


def _book_number(book_id) -> int:
    try:
        return int(str(book_id))
    except ValueError:
        raise SourceError(f"{NAME} book ids are whole numbers, not {book_id!r}") from None


def _similar_ids(seed: dict) -> list:
    """The seed's similar list. An empty or null list means the site has none."""
    ids = seed.get("cached_similar_book_ids")
    if "cached_similar_book_ids" not in seed or not (ids is None or isinstance(ids, list)):
        raise SourceError(f"{NAME} unexpected response, no usable cached_similar_book_ids: "
                          f"{json.dumps(seed, ensure_ascii=False)}")
    if not ids:
        log(f"{NAME}: the site has no similar list for this book.")
    return ids or []


def _add_hits(hits: list, books: list[Book], problems: list[str]) -> None:
    """Append a Book for each search hit. A hit that can't be one is quoted in `problems`."""
    for hit in hits:
        try:
            books.append(_book(hit.get("document"), len(books) + 1))
        except (AttributeError, TypeError, ValueError) as error:
            problems.append(unreadable(NAME, hit, error))
            continue
        others = {k: v for k, v in hit.items() if k != "document"}
        if others:
            log(f"{NAME}: search hit {books[-1].id} also holds, not used: {json.dumps(others, ensure_ascii=False)}")


def _add_in_order(wanted: list[int], found: list, books: list[Book], problems: list[str]) -> None:
    """Append the fetched books in the order of `wanted`. Whatever is missing or left over goes in `problems`."""
    by_id = {}
    asked = {str(i) for i in wanted}
    for entry in found:
        key = str(entry.get("id")) if isinstance(entry, dict) else None
        if key not in asked or key in by_id:
            problems.append(f"{NAME} sent an entry without an id, not asked for, or sent twice: "
                            f"{json.dumps(entry, ensure_ascii=False)}")
            continue
        by_id[key] = entry
    for number in wanted:
        entry = by_id.get(str(number))
        if entry is None:
            continue
        try:
            books.append(_book(entry, len(books) + 1))
        except (AttributeError, TypeError, ValueError) as error:
            problems.append(unreadable(NAME, entry, error))
    missing = [str(i) for i in wanted if str(i) not in by_id]
    if missing:
        problems.append(f"{NAME} did not return {len(missing)} of the {len(wanted)} similar books asked for, "
                        f"ids: {', '.join(missing)}")


def _book(entry: dict, rank: int) -> Book:
    """A Book from a `books` row or a search document. Keys the entry does not have stay null."""
    title = squash(entry.get("title"))
    if entry.get("id") in (None, "") or not title:
        raise ValueError("no id or title")
    book_id = str(entry["id"])
    # Search documents and `books` rows name some of the same things differently.
    featured = entry.get("featured_series") or entry.get("cached_featured_series") or {}
    image = entry.get("image") or entry.get("cached_image") or {}
    slug = entry.get("slug")
    return Book(
        rank=rank,
        id=book_id,
        title=title,
        authors=_authors(entry, book_id),
        url=f"https://hardcover.app/books/{slug}" if slug else None,
        rating=entry.get("rating"),
        ratings_count=entry.get("ratings_count"),
        readers_count=entry.get("users_count"),
        series=squash((featured.get("series") or {}).get("name")) or None,
        series_position=_position(featured.get("position"), book_id),
        isbns=entry.get("isbns"),
        description=entry.get("description") or None,
        genres=entry.get("genres") if "genres" in entry else _genres(entry.get("cached_tags")),
        alternative_titles=entry.get("alternative_titles"),
        year=entry.get("release_year"),
        cover_url=image.get("url"),
        raw=entry,
    )


def _genres(tags: dict | None) -> list[str] | None:
    """The names under "Genre" in a `books` row's tags, in the site's order."""
    if tags is None:
        return None
    return [t["tag"] for t in tags.get("Genre") or [] if t.get("tag")]


def _authors(entry: dict, book_id: str) -> list[str]:
    """Authors only, leaving out illustrators, translators and so on. `books` rows and most search documents give
    each contributor with a role; a document without roles has just `author_names`."""
    roles = entry.get("contributions") or entry.get("cached_contributors")
    if "author_names" in entry and not roles:
        names = entry["author_names"] or []
        if not isinstance(names, list):
            raise TypeError("author_names is not a list")
        people = [(name, name) for name in names]
    else:
        people = [((c.get("author") or {}).get("name"), c) for c in roles or []
                  if c.get("contribution") in ("Author", None)]
    authors = []
    for name, source in people:
        if squash(name):
            authors.append(squash(name))
        else:
            log(f"{NAME}: {book_id}: an author without a name is only in raw: {json.dumps(source, ensure_ascii=False)}")
    return authors


def _position(value, book_id: str) -> float | None:
    if value is None:
        return None
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    log(f"{NAME}: {book_id}: series position is not a number, so only in raw: {value!r}")
    return None


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
