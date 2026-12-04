"""Ask every source to search, find the book they agree on, and fetch similar books from those that have it."""

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial

import replies
from book import (Book, SearchResult, SimilarResult, find_book, full_title, main_title, normalise, pick_seed,
                  same_book, same_title, title_tier)
from sources import discover
from sources.common import describe, log

SOURCES = discover()
EXIT_STATUS = {"agreed": 0, "unconfirmed": 0, "disagreement": 2, "failed": 1}


def resolve(title: str, author: str | None = None, picks: dict[str, str] | None = None,
            sources: list | None = None, done=None) -> dict:
    """Which book the sources agree on, and what each one says is similar to it.

    Each source votes with its first candidate (by `author`, if given). `picks` (source name to book id) names
    the book instead. Each source keeps its own results; nothing is combined or ranked across sources.

    All sources are searched at once, then asked for similar books at once; each source gets one request at a time.
    `done(phase, name, result)`, if given, is called as each finishes, with phase "search" or "similar".
    """
    sources = SOURCES if sources is None else sources
    picks = picks or {}
    unknown = [name for name in picks if name not in {s.NAME for s in sources}]
    if unknown:
        raise ValueError(f"--pick names no such source: {', '.join(unknown)}")
    asked = {"title": title, "author": author}
    searches = _at_once({source.NAME: partial(_search, source, title, author) for source in sources},
                        partial(done, "search") if done else None)
    find = _picked if picks else _voted
    status, book, seeds, problems = find(searches, title, author, picks)

    asking = sources if status != "disagreement" else []
    fetched = _at_once({s.NAME: partial(_similar, s, seeds[s.NAME], asked, searches[s.NAME].error)
                        for s in asking if s.NAME in seeds}, partial(done, "similar") if done else None)
    results = {}
    for source in asking:
        name = source.NAME
        results[name] = fetched.get(name) or _not_fetched(name, asked, searches[name].error, problems.get(name))
    _check_title_only(results, searches)
    return {
        "asked": asked,
        "status": status,
        "confirmed": status == "agreed",
        "book": {"title": book.title, "authors": list(book.authors)} if book else None,
        "agreeing_sources": [name for name in searches if name in seeds],
        "candidates": {name: found.to_dict() for name, found in searches.items()},
        "results": {name: result.to_dict() for name, result in results.items()},
    }


def _at_once(jobs: dict, done=None) -> dict:
    """The result of each job, by name and in the jobs' order, running them all at the same time."""
    results = {}
    with ThreadPoolExecutor(max_workers=max(len(jobs), 1)) as pool:
        running = {pool.submit(job): name for name, job in jobs.items()}
        for finished in as_completed(running):
            name = running[finished]
            results[name] = finished.result()
            if done:
                done(name, results[name])
    return {name: results[name] for name in jobs}


def _voted(searches: dict[str, SearchResult], title: str, author: str | None, picks: dict) -> tuple:
    """The status, the book, each source's seed for it, and why any other source has none."""
    votes = {name: pick_seed(found.results, author, title) for name, found in searches.items()
             if not _authorless(found)}
    votes = {name: vote for name, vote in votes.items() if vote}
    without = {name: _no_vote(name, found, author) for name, found in searches.items() if name not in votes}
    if not votes:
        log("resolve: no source found the book.")
        return "failed", None, {}, without
    if len(votes) == 1:
        [(name, vote)] = votes.items()
        log(f"resolve: only {name} found the book, so it is unconfirmed.")
        return "unconfirmed", vote, votes, without
    groups = _group_votes(votes, searches)
    most = max(len(group) for group in groups)
    leaders = [group for group in groups if len(group) == most]
    if most * 2 <= len(votes):
        log(f"resolve: the sources disagree: no book has more than half of the {len(votes)} votes (most: {most}).")
        return "disagreement", None, {}, {}
    members = [votes[name] for name in leaders[0]]
    # Report the title most sources voted for (the longest of those, if level).
    counts = Counter(full_title(b.title) for b in members)
    book = max(members, key=lambda b: (counts[full_title(b.title)], len(full_title(b.title)), -len(b.title)))
    # Join on the longest title: it keeps any subtitle, so a source can't join with a differently subtitled book.
    longest = max(members, key=lambda b: len(normalise(b.title)))
    authors = list(dict.fromkeys(a for member in members for a in member.authors))
    others = list(dict.fromkeys(t for member in members for t in member.alternative_titles or [])) or None
    # Also look for any entirely different name the voters have for the book.
    names = {normalise(b.title): b.title for b in [longest, *members] if b is longest
             or title_tier(longest.title, b.title) == 3}
    targets = [Book(rank=1, id=longest.id, title=name, authors=authors, alternative_titles=others)
               for name in names.values()]
    seeds = {name: votes[name] for name in leaders[0]}
    problems = _join(searches, seeds, targets, votes)
    log(f"resolve: agreed on '{book.title}': {', '.join(n for n in searches if n in seeds)}.")
    return "agreed", book, seeds, problems


def _picked(searches: dict[str, SearchResult], title: str, author: str | None, picks: dict[str, str]) -> tuple:
    """As `_voted`, for a book the reader named by one or more source ids."""
    seeds, missing = {}, {}
    for name, found in searches.items():
        if name not in picks:
            continue
        seed = next((c for c in found.results if c.id == picks[name]), None)
        if seed:
            seeds[name] = seed
        else:
            missing[name] = f"{name}: --pick id {picks[name]} is not among its {len(found.results)} search candidates"
    if missing:
        skipped = "similar books not fetched, because a --pick id was not found"
        return "failed", None, {}, {name: missing.get(name, f"{name}: {skipped}") for name in searches}
    targets = list(seeds.values())
    votes = {name: pick_seed(found.results, author, title) for name, found in searches.items()}
    problems = _join(searches, seeds, targets, {name: vote for name, vote in votes.items() if vote})
    return "agreed", targets[0], seeds, problems


def _join(searches: dict[str, SearchResult], seeds: dict[str, Book], targets: list[Book],
          votes: dict[str, Book]) -> dict[str, str]:
    """Add to `seeds` every other source with one of `targets` among its candidates. Returns why the rest lack it."""
    problems = {}
    for name, found in searches.items():
        if name in seeds:
            continue
        find = _find_by_title if _authorless(found) else _find
        seed = next(filter(None, (find(target, found, searches, votes) for target in targets)), None)
        if seed:
            if _authorless(found):
                log(f"resolve: {name} gives no authors, so '{seed.title}' is matched on its title alone.")
            seeds[name] = seed
        else:
            problems[name] = (f"{name}: does not have the agreed book among its {len(found.results)} search candidates"
                              if found.results else _no_vote(name, found, None))
    return problems


def _find(target: Book, found: SearchResult, searches: dict[str, SearchResult],
          votes: dict[str, Book]) -> Book | None:
    """`find_book`, refusing a title that differs by a subtitle if it may well be another book.

    That is so when the votes hold two or more different subtitled forms of `target`, or when some source lists
    the two titles separately.
    """
    seed = find_book(target, found.results)
    if seed is None or same_title(target, seed):
        return seed
    subtitled = {normalise(vote.title) for vote in votes.values() if _short_for(target, vote)}
    return None if len(subtitled) > 1 or _listed_apart(target, seed, searches) else seed


def _authorless(found: SearchResult) -> bool:
    """True for a source that names no authors. It can't say which book is meant, so it doesn't vote."""
    return bool(found.results) and not any(c.authors for c in found.results)


def _find_by_title(target: Book, found: SearchResult, searches: dict, votes: dict) -> Book | None:
    """The first candidate with the same title as `target`, for a source with no authors to compare."""
    return next((c for c in found.results if same_title(target, c)), None)


def _listed_apart(a: Book, b: Book, searches: dict[str, SearchResult]) -> bool:
    """True if one source's own candidates have the titles of `a` and `b` as two entries by the same author,
    one of the authors of `a` or `b`."""
    either = Book(rank=1, id=a.id, title=a.title, authors=a.authors + b.authors)
    for found in searches.values():
        ours = [c for c in found.results if same_book(either, c)]
        titled_a = [c for c in ours if title_tier(a.title, c.title) == 1]
        titled_b = [c for c in ours if title_tier(b.title, c.title) == 1]
        if any(same_book(x, y) for x in titled_a for y in titled_b):
            return True
    return False


def _no_vote(name: str, found: SearchResult, author: str | None) -> str | None:
    """Why a source has no candidate to offer. None if its search error already says so."""
    if _authorless(found):
        return f"{name}: gives no authors, so it can only be matched to a book other sources agree on"
    if found.results:
        return f"{name}: none of the {len(found.results)} search results is by {author}"
    return None if found.error else f"{name}: no search results for this book"


def _group_votes(votes: dict[str, Book], searches: dict[str, SearchResult]) -> list[list[str]]:
    """The source names, grouped by the book they voted for.

    Votes with the same title and a shared author go together. A title without its subtitle then joins the longer
    one only if all the longer titles it matches are the same, so the order of the sources makes no difference.
    It never does if some source lists the two titles separately.
    """
    groups = []
    for name, vote in votes.items():
        same = [g for g in groups
                if any(same_book(vote, votes[o]) and same_title(vote, votes[o]) for o in g)]
        groups = [g for g in groups if g not in same] + [[n for g in same for n in g] + [name]]

    labels = list(range(len(groups)))
    for i, group in enumerate(groups):
        longer = [j for j, other in enumerate(groups)
                  if any(_short_for(votes[a], votes[b]) for a in group for b in other)]
        apart = any(_short_for(votes[a], votes[b]) and _listed_apart(votes[a], votes[b], searches)
                    for j in longer for a in group for b in groups[j])
        if not apart and len({normalise(votes[groups[j][0]].title) for j in longer}) == 1:
            for j in longer:
                old = labels[j]
                labels = [labels[i] if label == old else label for label in labels]
    merged = {}
    for label, group in zip(labels, groups):
        merged.setdefault(label, set()).update(group)
    return [[name for name in votes if name in members] for members in merged.values()]


def _short_for(a: Book, b: Book) -> bool:
    """True if `a` is `b` with the subtitle left off."""
    return (same_book(a, b) and not same_title(a, b) and title_tier(a.title, b.title) == 2
            and len(normalise(a.title)) < len(normalise(b.title)))


def _check_title_only(results: dict[str, SimilarResult], searches: dict[str, SearchResult]) -> None:
    """Mark each list from a source with no authors, and count how far the other lists bear it out."""
    doubtful = {name for name in results if _authorless(searches[name])}
    others = {main_title(b.title) for name, result in results.items() if name not in doubtful for b in result.results}
    for name in doubtful:
        result = results[name]
        result.matched_on_title_only = True
        if not result.results or not others:
            continue
        result.shared_with_others = sum(main_title(b.title) in others for b in result.results)
        warning = " It may be for a different book of the same name." if not result.shared_with_others else ""
        log(f"resolve: {name} was matched on title alone; {result.shared_with_others} of its {len(result.results)} "
            f"books are also suggested by another source.{warning}")


def _search(source, title: str, author: str | None) -> SearchResult:
    log(f"resolve: {source.NAME}: search starting...")
    started = time.monotonic()
    try:
        found = source.search(title, author)
    except Exception as error:  # one source failing must not stop the others
        found = SearchResult(source=source.NAME, error=describe(source.NAME, error))
        log(found.error)
    log(f"resolve: {source.NAME}: search finished in {time.monotonic() - started:.1f}s "
        f"with {len(found.results)} candidates{' and an error' if found.error else ''}.")
    return found


def _similar(source, seed: Book, asked: dict, search_error: str | None) -> SimilarResult:
    log(f"resolve: {source.NAME}: similar books starting for id {seed.id}...")
    started = time.monotonic()
    try:
        result = source.similar_to(seed.id, matched=seed)
    except Exception as error:  # one source failing must not stop the others
        result = SimilarResult(source=source.NAME, matched=seed, error=describe(source.NAME, error))
        log(result.error)
    result.asked = dict(asked)
    result.error = _with_search_error(search_error, result.error)
    log(f"resolve: {source.NAME}: similar books finished in {time.monotonic() - started:.1f}s "
        f"with {len(result.results)} books{' and an error' if result.error else ''}.")
    return result


def _not_fetched(name: str, asked: dict, search_error: str | None, problem: str | None) -> SimilarResult:
    error = _with_search_error(search_error, problem)
    log(f"resolve: {name}: {error}")
    return SimilarResult(source=name, asked=dict(asked), error=error)


def _with_search_error(search_error: str | None, error: str | None) -> str | None:
    return "; ".join(filter(None, [f"search: {search_error}" if search_error else None, error])) or None


def _show_candidates(candidates: dict) -> None:
    log("\nThe sources do not agree on the book. Their candidates:")
    for name, found in candidates.items():
        log(f"{name}:")
        if found["error"]:
            log(f"  error: {found['error']}")
        if not found["results"]:
            log("  no candidates")
        for book in found["results"]:
            log(f"  --pick {name}={book['id']}  {book['title']} by {', '.join(book['authors']) or 'unknown author'}")
    log("Run again with an author (-a), or name the book by adding one of these in the form --pick source=id.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("title", nargs="+", help="book title")
    parser.add_argument("-a", "--author", help="author name, to narrow the search")
    parser.add_argument("--pick", action="append", default=[], metavar="source=id",
                        help="use the book with this id in this source; may be given once for each source")
    parser.add_argument("--fresh", action="store_true", help="ask the sites again instead of using saved replies")
    args = parser.parse_args(argv)
    replies.FRESH = args.fresh
    title = " ".join(args.title).strip()
    if not title:
        parser.error("give a book title")
    names = [source.NAME for source in SOURCES]
    picks = {}
    for pick in args.pick:
        name, _, book_id = pick.partition("=")
        if name not in names or not book_id:
            parser.error(f"--pick must be source=id, with a source from {', '.join(names)}: {pick!r}")
        if name in picks:
            parser.error(f"--pick was given twice for {name}")
        picks[name] = book_id

    output = resolve(title, args.author, picks)
    if output["status"] == "disagreement":
        _show_candidates(output["candidates"])
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return EXIT_STATUS[output["status"]]


if __name__ == "__main__":
    sys.exit(main())
