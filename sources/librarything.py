"""Books similar to a given book according to LibraryThing (its web pages, loaded in a browser; no account)."""

import html
import re
import sys
from urllib.parse import quote_plus

from book import Book, SearchResult, SimilarResult
from sources.common import (Client, SourceError, apply_cap, cli, connect, get_page, load_config, log, reporting,
                            save_raw, similar_via_search, squash)

NAME = "librarything"
WORK_LINK = re.compile(r'href="/work/(\d+)[^"]*"[^>]*>(.*?)</a>', re.S)
AUTHOR_LINK = re.compile(r'href="/a/[^"]*"[^>]*>(.*?)</a>', re.S)


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate works for this title, in LibraryThing's order (first page of its title search)."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        site = settings["url"]
        page_url = f"{site}/search.php?searchtype=newwork_titles&term={quote_plus(title)}"
        log(f"{NAME}: searching for '{title}', this may take a while...")
        # The page fills in its results with a script, so this needs fetch: browser in config.yaml.
        found = get_page(NAME, client, page_url, wait_for="p.item")
        run.answered = True
        rows = re.findall(r'<p class="item">(.*?)</p>\s*<p class="si">(.*?)</td>', found, re.S)
        for item, info in rows:
            book = _linked_book(item, site, len(result.results) + 1)
            if book is None:
                run.problems.append(f"{NAME}: a search row has no work link: {item}")
                continue
            book.raw["info"] = _text(info)
            _add_counts(book)
            result.results.append(book)
        if not result.results:
            run.problems.append(f"{NAME}: no search results read from the page (none, or the layout changed), saved to "
                                f"{save_raw(NAME, f'search_{title}', found)}")
        _clean(result.results, settings)
        log(f"{NAME}: search gave {len(result.results)} candidates from the first page.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """The recommendations on this work's page: automatic ones first, then members' own picks."""
    result = SimilarResult(source=NAME, matched=matched or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        settings, client = _connect(client)
        found = re.search(r"/work/(\d+)", book_id)
        work = found.group(1) if found else book_id
        if not work.isdigit():
            raise SourceError(f"{NAME}: '{book_id}' is not a work id or work URL")
        log(f"{NAME}: fetching work {work}, this may take a while...")
        page = get_page(NAME, client, f"{settings['url']}/work/{work}/t/x",  # the /t/ slug isn't checked
                        wait_for="h1.h1_work_title")
        run.answered = True
        if matched is None:
            result.matched = _page_book(page, work)
        _add_recommendations(page, settings, result.results, run.problems)
        if run.problems or not result.results:
            run.problems.append(f"{NAME}: page saved to {save_raw(NAME, f'work_{work}', page)}")
        _clean(result.results, settings)
        apply_cap(NAME, result, settings["max_similar"])
        log(f"{NAME}: got {len(result.results)} recommendations.")
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the first candidate by `author`, and return its recommendations."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _clean(books: list[Book], settings: dict) -> None:
    """Leave out entries whose title matches a `drop_titles` pattern, naming each, and renumber the rest."""
    patterns = [re.compile(p, re.I) for p in settings.get("drop_titles") or []]
    kept = []
    for book in books:
        pattern = next((p for p in patterns if p.search(book.title)), None)
        if pattern:
            log(f"{NAME}: left out '{book.title}' by {', '.join(book.authors) or 'unknown'} "
                f"(drop_titles pattern {pattern.pattern} in config.yaml)")
        else:
            book.rank = len(kept) + 1
            kept.append(book)
    books[:] = kept


def _text(fragment: str) -> str:
    """Strip tags, decode entities, collapse whitespace."""
    return squash(html.unescape(re.sub(r"<[^>]+>", " ", fragment)))


def _linked_book(fragment: str, site: str, rank: int) -> Book | None:
    """The work linked in this piece of a page, or None if there is no work link with a title."""
    work, author = WORK_LINK.search(fragment), AUTHOR_LINK.search(fragment)
    if not work or not _text(work.group(2)):
        return None
    return Book(rank=rank, id=work.group(1), title=_text(work.group(2)),
                authors=[_text(author.group(1))] if author and _text(author.group(1)) else [],
                url=f"{site}/work/{work.group(1)}", raw={"html": fragment})


def _add_counts(book: Book) -> None:
    """Members and stars from a search row's line, such as '15,166 members , 631 reviews , ... , 4.33 stars'."""
    members = re.search(r"([\d,]+) members?\b", book.raw["info"])
    stars = re.search(r"(\d+(?:\.\d+)?) stars?\b", book.raw["info"])
    book.readers_count = int(members.group(1).replace(",", "")) if members else None
    book.rating = float(stars.group(1)) if stars else None


def _page_book(page: str, work: str) -> Book:
    """The work a page is about, from its headings."""
    title = re.search(r'<h1[^>]*class="h1_work_title"[^>]*>(.*?)</h1>', page, re.S)
    author = re.search(r"<h3[^>]*h3_work_author[^>]*>(.*?)</h3>", page, re.S)
    name = _text(author.group(1)).removeprefix("by ").strip() if author else ""
    return Book(rank=1, id=work, title=_text(title.group(1)) if title else None, authors=[name] if name else [])


def _add_recommendations(page: str, settings: dict, books: list[Book], problems: list[str]) -> None:
    """Append the automatic recommendations, then (if configured) the members' ones, each work once."""
    start = page.find("workpage_recs")
    end = page.find("member_recommendations_cards", start)
    automatic = page[start:end if end != -1 else None] if start != -1 else ""
    seen: dict[str, Book] = {}
    for chunk in re.findall(r'<div class="alt_title_author">(.*?)</div>', automatic, re.S):
        book = _linked_book(chunk, settings["url"], len(books) + 1)
        if book is None:
            problems.append(f"{NAME}: a recommendation has no work link: {chunk}")
        elif book.id not in seen:
            book.raw["list"] = "automatic"
            seen[book.id] = book
            books.append(book)
    if not seen:
        problems.append(f"{NAME}: no automatic recommendations read from the page")
    if end == -1:
        return
    if not settings["member_recommendations"]:
        log(f"{NAME}: member recommendations left out (member_recommendations is false in config.yaml).")
        return
    stop = page.find("Complete Recommendations", end)
    for card in re.split(r'<div class="card[ "]', page[end:stop if stop != -1 else None])[1:]:
        title = re.search(r'<div class="card_title">(.*?)</div>', card, re.S)
        if not title:
            continue
        book = _linked_book(title.group(1), settings["url"], len(books) + 1)
        if book is None:
            problems.append(f"{NAME}: a member recommendation has no work link: {title.group(1)}")
            continue
        if book.id not in seen:
            book.raw["list"] = "member"
            seen[book.id] = book
            books.append(book)
        seen[book.id].raw.setdefault("recommended_by", []).append(_recommender(card))


def _recommender(card: str) -> str | None:
    """Who picked this member recommendation, if the card says."""
    who = re.search(r'href="/profile/[^"]*"[^>]*>(.*?)</a>', card, re.S)
    if who:
        return _text(who.group(1))
    return "anonymous user" if re.search(r"users_with_text[^>]*>\s*<div>\s*anonymous user", card) else None


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
