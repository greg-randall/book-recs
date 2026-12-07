"""Books similar to a given book according to Audible (its public catalogue API, no account or key)."""

import json
import math
import re
import sys
from html.parser import HTMLParser
from urllib.parse import quote

from book import Book, SearchResult, SimilarResult
from sources.common import (Client, SourceError, add_books, cli, connect, language_code, load_config, log, reporting,
                            similar_via_search, squash, unexpected)

NAME = "audible"
RESPONSE_GROUPS = "contributors,media,product_attrs,product_desc,product_extended_attrs,series,category_ladders,rating"
SITE_MAXIMUM = 50  # the most similar books one request may ask for
# A contributor with a role like this after the name ("Jane Doe - translator") is not an author.
ROLE = re.compile(r"\b(translat\w*|illustrat\w*|editors?|edited|contribut\w*|foreword|introduc\w*|adapt\w*|"
                  r"afterword|preface)\b", re.IGNORECASE)
BLOCK_TAGS = {"br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol", "p", "ul"}


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate books for this title and author, best first."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        text = f"{title} {author}" if author else title
        wanted = settings["search_results"]
        log(f"{NAME}: searching for '{text}', this may take a while...")
        params = {"keywords": text, "num_results": wanted, "products_sort_by": "Relevance",
                  "response_groups": RESPONSE_GROUPS}
        found = _get(client, settings, "/catalog/products", params, "products")
        run.answered = True
        _add_books(found, settings, result.results, run.problems)
        log(f"{NAME}: search gave {len(result.results)} candidates.")
        if len(found) >= wanted:
            log(f"{NAME}: that is as many as search_results={wanted} in config.yaml asks for; there may be more.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """Books similar to the book with this ASIN, from Audible's /sims list."""
    given = matched
    result = SimilarResult(source=NAME, matched=given or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        settings, client = _connect(client)
        cap = settings["max_similar"]
        wanted = min(cap or SITE_MAXIMUM, SITE_MAXIMUM)
        log(f"{NAME}: fetching up to {wanted} similar books, this may take a while...")
        params = {"num_results": wanted, "response_groups": RESPONSE_GROUPS}
        found = _get(client, settings, f"/catalog/products/{quote(book_id, safe='')}/sims", params,
                     "similar_products")
        run.answered = True
        _add_books(found, settings, result.results, run.problems)
        if given is None:
            result.matched = _look_up(client, settings, book_id) or result.matched
        log(f"{NAME}: got {len(result.results)} similar books.")
        # A cap below the site's maximum has cut the list if the site filled the whole request.
        if cap is not None and (len(found) > cap or (cap < SITE_MAXIMUM and len(found) == cap)):
            result.limited_by_config = True
            del result.results[cap:]
            log(f"{NAME}: max_similar={cap} in config.yaml cut the list: keeping {len(result.results)} books.")
        elif len(found) >= SITE_MAXIMUM:
            log(f"{NAME}: Audible gives at most {SITE_MAXIMUM} similar books per request; there may be more.")
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the first candidate by `author`, and return the books similar to it."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _look_up(client: Client, settings: dict, asin: str) -> Book | None:
    """The book with this ASIN, to name it when only the id was given. Not finding it is no error."""
    try:
        body = client.get_json(f"https://api.audible{settings['domain']}/1.0/catalog/products/{quote(asin, safe='')}",
                               {"response_groups": RESPONSE_GROUPS})
        return _book(body["product"], settings["domain"], 1)
    except (SourceError, AttributeError, KeyError, TypeError, ValueError) as error:
        log(f"{NAME}: could not look up the title of {asin}: {type(error).__name__}: {error}")
        return None


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _get(client: Client, settings: dict, path: str, params: dict, key: str) -> list:
    """The list of products under `key` in the answer to one catalogue request."""
    body = client.get_json(f"https://api.audible{settings['domain']}/1.0{path}", params)
    found = body.get(key) if isinstance(body, dict) else None
    if not isinstance(found, list):
        raise unexpected(NAME, key, body)
    # We have not confirmed what else Audible sends (such as a total count), so show it.
    others = {k: v for k, v in body.items() if k not in (key, "response_groups")}
    if others:
        log(f"{NAME}: the reply also holds, not used: {json.dumps(others, ensure_ascii=False)}")
    return found


def _add_books(products: list, settings: dict, books: list[Book], problems: list[str]) -> None:
    """Append a Book for each product."""
    def make(product, rank):
        if not product.get("asin") or not product.get("title"):
            raise ValueError("no asin or title")
        return _book(product, settings["domain"], rank)

    add_books(NAME, products, make, books, problems)


def _book(product: dict, domain: str, rank: int) -> Book:
    asin = str(product["asin"])
    rating = (product.get("rating") or {}).get("overall_distribution") or {}
    series = next((s for s in product.get("series") or [] if s.get("title")), {})
    language = product.get("language")
    summary = product.get("publisher_summary")
    return Book(
        rank=rank,
        id=asin,
        asin=asin,
        title=squash(product["title"]),
        authors=_names(product.get("authors"), asin, authors_only=True),
        url=f"https://www.audible{domain}/pd/{asin}",
        language=language_code(NAME, language),
        rating=_number(rating.get("average_rating"), float, "average_rating", asin),
        ratings_count=_number(rating.get("num_ratings"), int, "num_ratings", asin),
        series=squash(series.get("title")) or None,
        series_position=_number(series.get("sequence"), float, "series sequence", asin),
        duration_minutes=_number(product.get("runtime_length_min"), int, "runtime_length_min", asin) or None,
        narrators=None if product.get("narrators") is None else _names(product["narrators"], asin),
        description=(_plain_text(summary, asin) or None) if summary else None,
        genres=_genres(product.get("category_ladders")),
        cover_url=_cover(product.get("product_images")),
        raw=product,
    )


def _cover(images: dict | None) -> str | None:
    """The largest of the cover images, which are listed by width."""
    sizes = [k for k in images or {} if k.isdigit()]
    return images[max(sizes, key=int)] if sizes else None


def _names(people: list | None, asin: str, authors_only: bool = False) -> list[str]:
    """The contributors' names, in order. With `authors_only`, those marked with another role are left out."""
    names = []
    for person in people or []:
        name = squash(person.get("name"))
        if not name:
            log(f"{NAME}: {asin}: a contributor without a name is only in raw: "
                f"{json.dumps(person, ensure_ascii=False)}")
            continue
        if authors_only and " - " in name:
            if ROLE.search(name.rsplit(" - ", 1)[1]):
                continue
            log(f"{NAME}: {asin}: unrecognised role, so kept as an author: {name}")
        names.append(name)
    return names


def _genres(ladders: list | None) -> list[str] | None:
    """Every category name on every ladder, once each, in order."""
    if ladders is None:
        return None
    names = (squash(step.get("name")) for ladder in ladders for step in ladder.get("ladder") or [])
    return list(dict.fromkeys(filter(None, names)))


def _number(value, kind: type, label: str, asin: str):
    """`value` as a float or int, or None if there is none or it is not a finite number."""
    if value is None or value == "":
        return None
    try:
        number = kind(value)
        if math.isfinite(number):
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    log(f"{NAME}: {asin}: {label} is not a number, so only in raw: {value!r}")
    return None


class _Text(HTMLParser):
    """Collects the text of an HTML fragment, starting a new line at each block tag."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in BLOCK_TAGS:
            self.parts.append("\n")

    handle_endtag = handle_startendtag = lambda self, tag, attrs=None: self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        self.parts.append(data)


def _plain_text(html: str, asin: str) -> str:
    """The text of an HTML summary, whole, one line per block."""
    parser = _Text()
    parser.feed(html)
    if parser.rawdata.startswith("<"):  # close() would drop this and everything after it
        log(f"{NAME}: {asin}: the summary has unfinished markup, kept as text: {parser.rawdata}")
        parser.parts.append(parser.rawdata)
    else:
        parser.close()
    lines = (squash(line) for line in "".join(parser.parts).split("\n"))
    return "\n".join(filter(None, lines))


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
