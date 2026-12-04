"""Books similar to a given book according to Goodreads (its unofficial internal GraphQL API)."""

import sys

import sitekeys
from book import Book, SearchResult, SimilarResult
from sources.common import (Client, SourceError, add_books, cli, connect, language_code, load_config, log, reporting,
                            similar_via_search, squash, unexpected)

NAME = "goodreads"

SEARCH_QUERY = """
query Search($q: String!) {
  getSearchSuggestions(query: $q) {
    edges { ... on SearchBookEdge { node {
      id title webUrl primaryContributorEdge { node { name } }
    } } }
  }
}
"""

SIMILAR_QUERY = """
query Similar($id: ID!, $limit: Int, $after: String) {
  getSimilarBooks(id: $id, pagination: {limit: $limit, after: $after}) {
    totalCount
    pageInfo { hasNextPage nextPageToken }
    edges { node {
      id legacyId title webUrl
      details { language { name } }
      primaryContributorEdge { node { name } }
      stats { averageRating ratingsCount }
    } }
  }
}
"""


BOOK_QUERY = """
query Book($id: ID!) {
  getBook(id: $id) {
    id title webUrl
    details { language { name } }
    primaryContributorEdge { node { name } }
    stats { averageRating ratingsCount }
  }
}
"""


def search(title: str, author: str | None = None, client: Client | None = None) -> SearchResult:
    """Candidate books for this title and author, best first."""
    result = SearchResult(source=NAME)
    with reporting(result) as run:
        settings, client = _connect(client)
        text = f"{title} {author}" if author else title
        log(f"{NAME}: searching for '{text}', this may take a while...")
        found, problem = _query(client, settings, SEARCH_QUERY, {"q": text}, "getSearchSuggestions")
        run.answered = True
        # The query only selects book suggestions, so any other kind arrives as an empty edge.
        edges = [e for e in found["edges"] if e != {}]
        if len(edges) < len(found["edges"]):
            log(f"{NAME}: {len(found['edges']) - len(edges)} suggestion(s) were not books and are not candidates.")
        _add_books(edges, result.results, run.problems)
        if problem:
            run.problems.append(problem)
        log(f"{NAME}: search gave {len(result.results)} candidates.")
    return result


def similar_to(book_id: str, matched: Book | None = None, client: Client | None = None) -> SimilarResult:
    """Books similar to the book with this Goodreads id, from every page the site offers."""
    given = matched
    result = SimilarResult(source=NAME, matched=given or Book(rank=1, id=book_id, title=None, authors=[]))
    with reporting(result) as run:
        pages = 0
        settings, client = _connect(client)
        cap = settings["max_similar"]
        after, seen_tokens = None, set()
        while True:
            log(f"{NAME}: fetching page {pages + 1} of similar books ({len(result.results)} so far)...")
            variables = {"id": book_id, "limit": settings["page_size"], "after": after}
            found, problem = _query(client, settings, SIMILAR_QUERY, variables, "getSimilarBooks")
            pages += 1
            run.answered = True
            result.available = found.get("totalCount")
            _add_books(found["edges"], result.results, run.problems)
            log(f"{NAME}: got page {pages}: {len(result.results)} books so far, "
                f"the site reports {result.available} available.")
            info = found.get("pageInfo")
            if cap is not None and (len(result.results) > cap
                                    or (len(result.results) == cap and info and info.get("hasNextPage"))):
                result.limited_by_config = True
                log(f"{NAME}: max_similar={cap} in config.yaml cut the list: keeping {cap} books, "
                    f"the site reports {result.available} available.")
                del result.results[cap:]
            if problem:
                run.problems.append(problem)
                break
            if result.limited_by_config or not found["pageInfo"]["hasNextPage"]:
                break
            after = info.get("nextPageToken")
            if not after or after in seen_tokens:
                run.problems.append(f"{NAME} next-page token {'repeated' if after else 'missing'} "
                                    f"although the site says there are more pages")
                break
            seen_tokens.add(after)
        if given is None:
            result.matched = _look_up(client, settings, book_id) or result.matched
    return result


def similar(title: str, author: str | None = None, client: Client | None = None) -> SimilarResult:
    """Search, take the first candidate by `author`, and return the books similar to it."""
    return similar_via_search(NAME, title, author, client, _connect, search, similar_to)


def _look_up(client: Client, settings: dict, book_id: str) -> Book | None:
    """The book with this id, to name it when only the id was given. Not finding it is no error."""
    try:
        body = _post(client, settings, BOOK_QUERY, {"id": book_id})
        node = body["data"]["getBook"]
        if not node or not node.get("title"):
            raise ValueError(f"no book in the reply: {body}")
        return _book(node, 1)
    except (SourceError, AttributeError, KeyError, TypeError, ValueError) as error:
        log(f"{NAME}: could not look up the title of {book_id}: {type(error).__name__}: {error}")
        return None


def _connect(client: Client | None) -> tuple[dict, Client]:
    """This source's settings, and the given client or a new one."""
    return connect(NAME, client, load_config, Client)


def _post(client: Client, settings: dict, query: str, variables: dict) -> dict:
    """One request to the API, with the key Goodreads' own pages use."""
    return sitekeys.with_key(NAME, settings, lambda url, key: client.post_json(
        url, {"query": query, "variables": variables}, {"X-Api-Key": key}))


def _query(client: Client, settings: dict, query: str, variables: dict, name: str) -> tuple[dict, str | None]:
    """The answer to one query, and the GraphQL error messages if the site sent any along with it."""
    body = _post(client, settings, query, variables)
    reply = body if isinstance(body, dict) else {}
    problem = None
    if reply.get("errors"):
        messages = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in reply["errors"])
        problem = f"{NAME} query failed: {messages}"
    data = reply.get("data")
    found = data.get(name) if isinstance(data, dict) else None
    if not isinstance(found, dict) or not isinstance(found.get("edges"), list):
        raise SourceError(problem) if problem else unexpected(NAME, name, body)
    return found, problem


def _add_books(edges: list, books: list[Book], problems: list[str]) -> None:
    """Append a Book for each edge."""
    def make(edge, rank):
        node = (edge or {}).get("node") or {}
        if not node.get("id") or not node.get("title"):
            raise ValueError("no id or title")
        return _book(node, rank)

    add_books(NAME, edges, make, books, problems)


def _book(node: dict, rank: int) -> Book:
    contributor = (node.get("primaryContributorEdge") or {}).get("node") or {}
    stats = node.get("stats") or {}
    language = (node.get("details") or {}).get("language") or {}
    name = squash(contributor.get("name"))
    return Book(
        rank=rank,
        id=str(node["id"]),
        title=squash(node["title"]),
        authors=[name] if name else [],
        url=node.get("webUrl"),
        language=language_code(NAME, language.get("name")),
        rating=stats.get("averageRating"),
        ratings_count=stats.get("ratingsCount"),
        raw=node,
    )


if __name__ == "__main__":
    sys.exit(cli(sys.modules[__name__]))
