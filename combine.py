"""Combine the similar-book lists in a saved resolve.py result into one ranked list.

Books suggested by more sites come first; among books with the same number of sites, the one listed higher on
average comes first. Ratings are shown, as a standing within each site, but do not change the order. Nothing is
asked of any site.
"""

import argparse
import json
import re
import sys
from bisect import bisect_left
from collections import Counter
from pathlib import Path
from statistics import mean, median

from book import Book, full_title, main_title, normalise, same_title, shared_author, title_tier

HERE = Path(__file__).resolve().parent
POOL_PATH = HERE / "cache" / "ratings.json"
RESULTS_DIR = HERE / "results"
RATED_SITES = ("goodreads", "audible", "hardcover")


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _authors(book: Book) -> bool:
    """True if the entry names an author."""
    return any(normalise(a) for a in book.authors if a)


class _Groups:
    """Which entries are the same book (union-find over entry numbers)."""

    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.parent[self.find(j)] = self.find(i)

    def members(self) -> list[list[int]]:
        found: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            found.setdefault(self.find(i), []).append(i)
        return list(found.values())


def group_entries(entries: list[tuple[str, Book]]) -> tuple[list[list[int]], list[str]]:
    """The (site, book) entries grouped by book, and notes on entries that could have been one of several books.

    With a shared author: the same title or an alternative title; then a title with its subtitle left off, if only
    one longer title fits and no site lists the two apart. An entry without authors joins by exact title, if only
    one group has that title.
    """
    groups = _Groups(len(entries))
    authored = [i for i, (_, b) in enumerate(entries) if _authors(b)]
    own: dict[str, list[int]] = {}
    for i in authored:
        own.setdefault(full_title(entries[i][1].title), []).append(i)
    for same in own.values():
        for n, i in enumerate(same):
            for j in same[:n]:
                if shared_author(entries[i][1], entries[j][1]):
                    groups.join(j, i)
    for i in authored:
        book = entries[i][1]
        for title in book.alternative_titles or []:
            for j in own.get(full_title(title), []):
                if shared_author(book, entries[j][1]):
                    groups.join(i, j)
    _join_subtitles(entries, authored, own, groups)

    titled: dict[str, set[int]] = {}
    for i in authored:
        titled.setdefault(full_title(entries[i][1].title), set()).add(groups.find(i))
    notes, alone = [], {}
    for i, (site, book) in enumerate(entries):
        if _authors(book):
            continue
        title = full_title(book.title)
        found = titled.get(title, set())
        if len(found) == 1:
            groups.join(next(iter(found)), i)
            continue
        if found:
            notes.append(f"{site}: '{book.title}' names no author and {len(found)} books have that title, "
                         f"so it is listed on its own")
        if title:
            groups.join(alone.setdefault(title, i), i)
    return groups.members(), notes


def _join_subtitles(entries: list, authored: list[int], own: dict, groups: _Groups) -> None:
    members: dict[int, list[int]] = {}
    for i in authored:
        members.setdefault(groups.find(i), []).append(i)
    longer: dict[str, list[int]] = {}
    for i in authored:
        title = entries[i][1].title
        if main_title(title) != full_title(title) and title_tier(main_title(title), title) == 2:
            longer.setdefault(main_title(title), []).append(i)
    joins = []
    for title, long_ones in longer.items():
        for short in {groups.find(i) for i in own.get(title, [])}:
            fits = [i for i in long_ones if any(shared_author(entries[i][1], entries[j][1]) for j in members[short])]
            if not fits or len({full_title(entries[i][1].title) for i in fits}) != 1:
                continue
            sites = {entries[j][0] for j in members[short]}
            others = {entries[j][0] for i in fits for j in members[groups.find(i)]}
            if not sites & others:
                joins.append((short, fits))
    for short, fits in joins:
        for i in fits:
            groups.join(short, i)


def _seed_forms(data: dict) -> list[Book]:
    """Every form of the asked book that the sites matched, with any alternative titles their search gave."""
    forms = [Book(rank=1, id="", title=data["book"]["title"], authors=data["book"]["authors"])]
    for name, result in data["results"].items():
        matched = result["seed"]["matched"]
        if not matched or not matched.get("title"):
            continue
        found = next((c for c in data["candidates"].get(name, {}).get("results", []) if c["id"] == matched["id"]), {})
        forms.append(Book(rank=1, id=matched["id"], title=matched["title"], authors=matched["authors"],
                          alternative_titles=found.get("alternative_titles")))
    return forms


def _is_seed(book: Book, forms: list[Book]) -> bool:
    return any(same_title(form, book) and (not _authors(book) or not _authors(form) or shared_author(form, book))
               for form in forms)


def collect(data: dict) -> tuple[list, dict, list[str]]:
    """The (site, book) entries to combine, what each site contributed, and the entries that were the asked book."""
    forms = _seed_forms(data)
    entries, sources, removed = [], {}, []
    for name, result in data["results"].items():
        books = [Book(**b) for b in result["results"]]
        info = {"listed": len(books), "used": bool(books), "note": None, "error": result["error"]}
        sources[name] = info
        if books and result.get("matched_on_title_only") and not result.get("shared_with_others"):
            info["used"] = False
            info["note"] = ("left out: it names no authors and shares no title with another site, "
                            "so it may be about a different book")
            continue
        for book in books:
            if _is_seed(book, forms):
                removed.append(f"{name} #{book.rank}: {book.title}")
            else:
                entries.append((name, book))
    return entries, sources, removed


def site_rating(site: str, book: dict) -> tuple[float, int] | None:
    """The rating and number of ratings to compare, if the site gave one. For Audible, the story rating, because
    the overall one includes the narration."""
    if site not in RATED_SITES:
        return None
    rating, count = book.get("rating"), book.get("ratings_count")
    if site == "audible":
        story = ((book.get("raw") or {}).get("rating") or {}).get("story_distribution") or {}
        rating, count = story.get("average_rating"), story.get("num_ratings")
    return (float(rating), int(count)) if rating and count else None


def update_pool(data: dict, path: Path) -> dict:
    """Add every rating in this result to the saved pool (one per site and book id, newest wins) and return it."""
    pool = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for part in ("candidates", "results"):
        for site, found in data[part].items():
            for book in found["results"]:
                rating = site_rating(site, book)
                if rating:
                    pool.setdefault(site, {})[book["id"]] = list(rating)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(pool), encoding="utf-8")
    temporary.replace(path)
    return pool


def standing_scales(pool: dict) -> dict:
    """For each site, a function from (rating, count) to the percentage of the site's pool rated lower, after
    pulling each rating toward the pool's mean: (n*r + m*C) / (n + m), with m the median number of ratings."""
    scales = {}
    for site, books in pool.items():
        typical = mean(r for r, _ in books.values())
        weight = median(n for _, n in books.values())

        def adjusted(rating, count, typical=typical, weight=weight):
            return (count * rating + weight * typical) / (count + weight)

        ordered = sorted(adjusted(r, n) for r, n in books.values())

        def standing(rating, count, adjusted=adjusted, ordered=ordered):
            return 100 * bisect_left(ordered, adjusted(rating, count)) / len(ordered)

        scales[site] = standing
    return scales


def duration_text(minutes: int | None) -> str:
    """'16h 10m', or '' if there is no duration."""
    if not minutes:
        return ""
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest:02}m" if hours else f"{rest}m"


def _site_entry(site: str, books: list[Book], scale) -> dict:
    """What one site said about a book, from its best-placed entry; its other entries for the book are kept."""
    books = sorted(books, key=lambda b: b.rank)
    entry = {k: v for k, v in books[0].to_dict().items() if k not in ("raw", "rank") and v is not None}
    entry = {"position": books[0].rank, **entry}
    rated = [r for r in (site_rating(site, b.to_dict()) for b in books) if r]
    if rated:
        rating, count = max(rated, key=lambda r: r[1])
        if site == "audible":
            entry["story_rating"], entry["story_ratings_count"] = rating, count
        entry["rating_standing"] = round(scale(rating, count))
    if len(books) > 1:
        entry["other_entries"] = [{"position": b.rank, "id": b.id, "title": b.title, "url": b.url} for b in books[1:]]
    return entry


def _combined_book(members: list[tuple[str, Book]], scales: dict) -> dict:
    by_site: dict[str, list[Book]] = {}
    for site, book in members:
        by_site.setdefault(site, []).append(book)
    sites = {site: _site_entry(site, books, scales.get(site)) for site, books in by_site.items()}
    # Name the book as most entries do, in the shortest of those spellings that has authors.
    common = Counter(full_title(b.title) for _, b in members).most_common(1)[0][0]
    shown = min((b for _, b in members if full_title(b.title) == common),
                key=lambda b: (not b.authors, len(b.title)))
    authors = shown.authors or next((b.authors for _, b in members if b.authors), [])
    standings = [s["rating_standing"] for s in sites.values() if "rating_standing" in s]
    return {
        "title": shown.title,
        "authors": authors,
        "site_count": len(sites),
        "average_position": mean(s["position"] for s in sites.values()),
        "rating_standing": round(mean(standings)) if standings else None,
        "duration_minutes": sites.get("audible", {}).get("duration_minutes"),
        "sites": sites,
    }


def combine(data: dict, pool_path: Path = POOL_PATH) -> dict:
    """One ranked list from the output of resolve.py."""
    if not data.get("book") or not data.get("results"):
        raise ValueError(f"this result has no book and lists to combine (status: {data.get('status')})")
    pool = update_pool(data, pool_path)
    scales = standing_scales(pool)
    entries, sources, removed = collect(data)
    groups, notes = group_entries(entries)
    books = [_combined_book([entries[i] for i in group], scales) for group in groups]
    books.sort(key=lambda b: (-b["site_count"], b["average_position"], normalise(b["title"])))
    return {
        "book": data["book"],
        "status": data["status"],
        "sources": sources,
        "removed_as_the_asked_book": removed,
        "notes": notes,
        "rating_pool": {site: len(found) for site, found in pool.items()},
        "books": [{"rank": rank, **book} for rank, book in enumerate(books, 1)],
    }


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _site_line(site: str, entry: dict) -> str:
    parts = [f"**{site}** #{entry['position']}: {entry['title']}"]
    if "story_rating" in entry:
        parts.append(f"story {entry['story_rating']:.2f} ({entry['story_ratings_count']:,})")
    if "rating" in entry:
        count = f" ({entry['ratings_count']:,})" if "ratings_count" in entry else ""
        parts.append(f"rating {entry['rating']:.2f}{count}")
    if "rating_standing" in entry:
        parts.append(f"standing {entry['rating_standing']}%")
    if "readers_count" in entry:
        parts.append(f"{entry['readers_count']:,} readers")
    if "series" in entry:
        number = f" #{entry['series_position']:g}" if "series_position" in entry else ""
        parts.append(f"series {entry['series']}{number}")
    if "duration_minutes" in entry:
        parts.append(f"length {duration_text(entry['duration_minutes'])}")
    for key in ("year", "language"):
        if key in entry:
            parts.append(f"{key} {entry[key]}")
    if entry.get("genres"):
        parts.append("genres " + ", ".join(entry["genres"]))
    if entry.get("url"):
        parts.append(f"[page]({entry['url']})")
    if "other_entries" in entry:
        parts.append("also " + ", ".join(f"#{o['position']} {o['title']}" for o in entry["other_entries"]))
    return "- " + " · ".join(parts)


def readable(combined: dict) -> str:
    """The combined list as Markdown: a table of every book, then what each site said about it."""
    book = combined["book"]
    lines = [f"# Books like {book['title']} by {', '.join(book['authors'])}", "",
             "Ordered by number of sites, then average list position. \"Standing\" is how the book's ratings "
             "compare with others on the same sites, and does not affect the order. Descriptions and covers are in "
             "the JSON.", "",
             "| Site | Listed | Note |", "|---|---|---|"]
    for name, info in combined["sources"].items():
        note = "; ".join(filter(None, [info["note"], info["error"]]))
        lines.append(f"| {name} | {info['listed']} | {_cell(note)} |")
    pool = ", ".join(f"{site} {size:,}" for site, size in combined["rating_pool"].items())
    lines += ["", f"Books in the rating pool: {pool or 'none'}."]
    for title, found in (("Left out as the book you asked about", combined["removed_as_the_asked_book"]),
                         ("Notes", combined["notes"])):
        if found:
            lines += ["", f"## {title}", ""] + [f"- {item}" for item in found]
    lines += ["", f"## All {len(combined['books'])} books", "",
              "| # | Book | Author | Sites | Standing | Length | Positions |", "|---|---|---|---|---|---|---|"]
    for b in combined["books"]:
        positions = ", ".join(f"{site} {entry['position']}" for site, entry in b["sites"].items())
        standing = "" if b["rating_standing"] is None else f"{b['rating_standing']}%"
        lines.append(f"| {b['rank']} | {_cell(b['title'])} | {_cell(', '.join(b['authors']))} | {b['site_count']} "
                     f"| {standing} | {duration_text(b['duration_minutes'])} | {positions} |")
    lines += ["", "## Details"]
    for b in combined["books"]:
        lines += ["", f"### {b['rank']}. {b['title']}, {', '.join(b['authors']) or 'author not given'}", ""]
        lines += [_site_line(site, entry) for site, entry in b["sites"].items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="the saved output of resolve.py")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.result.read_text(encoding="utf-8"))
        combined = combine(data)
    except (OSError, ValueError) as error:
        log(f"combine: {error}")
        return 1
    name = re.sub(r"\W+", "-", combined["book"]["title"].casefold()).strip("-") or "combined"
    path = RESULTS_DIR / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(readable(combined), encoding="utf-8")
    for source, info in combined["sources"].items():
        if info["note"]:
            log(f"combine: {source}: {info['note']}")
    log(f"combine: {len(combined['books'])} books from {sum(i['used'] for i in combined['sources'].values())} sites; "
        f"readable list in {path}")
    print(json.dumps(combined, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
