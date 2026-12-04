"""Books recommended on whatshouldireadnext.com (its public search key, then the book's page)."""

import json
import sys
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

import sitekeys
from book import Book, SearchResult, SimilarResult
from sources.common import (Client, add_books, apply_cap, cli, connect, get_page, load_config, log, reporting, save_raw,
                            similar_via_search, squash, unexpected)

NAME = "whatshouldireadnext"


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate books for this title and author, best first, from the search the site's own page makes."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        site, wanted = settings["url"], settings["search_results"]
        text = f"{title} {author}" if author else title
        params = {"q": text, "query_by": "title,primary_author_name", "query_by_weights": "2,1", "num_typos": "2",
                  "per_page": wanted, "page": 1, "sort_by": "_text_match:desc,popularity_score:desc",
                  "include_fields": "id,title,slug,primary_author_name,first_published_year"}
        log(f"{NAME}: searching for '{text}', this may take a while...")
        body = sitekeys.with_key(NAME, settings, lambda url, key: client.get_json(
            url, params, {"X-TYPESENSE-API-KEY": key, "Origin": site, "Referer": site + "/"}))
        hits = body.get("hits") if isinstance(body, dict) else None
        if not isinstance(hits, list):
            raise unexpected(NAME, "search", body)
        run.answered = True
        add_books(NAME, hits, lambda hit, rank: _found(hit, site, rank), result.results, run.problems)
        total = body.get("found")
        log(f"{NAME}: search gave {len(result.results)} candidates of {total} matches (search_results={wanted}).")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """The books this book's page recommends (by slug or full URL), from the list the page publishes as data."""
    result = SimilarResult(source=NAME, matched=matched or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        settings, client = _connect(client)
        if book_id.startswith("http"):
            path = urlsplit(book_id).path
        else:
            path = "/books/" + book_id.strip("/").removeprefix("books/")
        log(f"{NAME}: fetching {path}, this may take a while...")
        page = get_page(NAME, client, settings["url"] + path, headers={"Accept": "text/html"},
                        wait_for='script[type="application/ld+json"]')
        run.answered = True
        data = _page_data(page)
        if matched is None:
            about = next((d for d in data if d.get("@type") == "Book"), None)
            if about:
                result.matched.title = squash(about.get("name")) or None
                result.matched.authors = _authors(about.get("author"))
        listing = next((d for d in data if d.get("@type") == "ItemList"), None)
        if listing is None:
            run.problems.append(f"{NAME}: the page has no list of recommendations, saved to "
                                f"{save_raw(NAME, f'page_{path}', page)}")
        else:
            _add_books(listing.get("itemListElement") or [], result.results, run.problems)
            result.available = listing.get("numberOfItems")
        apply_cap(NAME, result, settings["max_similar"])
        log(f"{NAME}: got {len(result.results)} recommended books.")
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the best candidate, and return the books its page recommends."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _page_data(page: str) -> list[dict]:
    """The JSON-LD blocks of a page (the description of itself that it publishes for search engines)."""
    blocks = []
    for script in BeautifulSoup(page, "html.parser").find_all("script", type="application/ld+json"):
        try:
            found = json.loads(script.string or "")
        except ValueError as error:
            log(f"{NAME}: a data block on the page is not JSON ({error}): {script.string}")
            continue
        blocks += [d for d in (found if isinstance(found, list) else [found]) if isinstance(d, dict)]
    return blocks


def _authors(value) -> list[str]:
    """The names in a JSON-LD author entry: one person or a list of them."""
    people = value if isinstance(value, list) else [value]
    return [squash(p.get("name")) for p in people if isinstance(p, dict) and squash(p.get("name"))]


def _found(hit: dict, site: str, rank: int) -> Book:
    """A Book from one search hit."""
    found = hit["document"]
    if not found.get("slug") or not squash(found.get("title")):
        raise ValueError("no slug or title")
    name = squash(found.get("primary_author_name"))
    return Book(rank=rank, id=found["slug"], title=squash(found["title"]), authors=[name] if name else [],
                url=f"{site}/books/{found['slug']}", year=found.get("first_published_year"), raw=found)


def _add_books(entries: list, books: list[Book], problems: list[str]) -> None:
    """A Book for each list entry, in order. An entry without a page of its own has its title as its id."""
    def make(entry, rank):
        item = entry.get("item") or entry
        title = squash(item.get("name") or entry.get("name"))
        if not title:
            raise ValueError("no name")
        url = item.get("url") or entry.get("url")
        return Book(rank=rank, id=urlsplit(url).path.removeprefix("/books/") if url else title, title=title,
                    authors=_authors(item.get("author")), url=url, isbns=[item["isbn"]] if item.get("isbn") else None,
                    description=item.get("description") or None, cover_url=item.get("image") or None, raw=entry)

    add_books(NAME, entries, make, books, problems)


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
