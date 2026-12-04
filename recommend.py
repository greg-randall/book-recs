"""Books like the one you name: ask every site, combine their lists, and show the result to read.

The full list and the data behind it are saved in results/; nothing but the readable list goes to the screen.
"""

import argparse
import contextlib
import csv
import json
import random
import re
import sys
import time
from pathlib import Path

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

import combine
import replies
from resolve import EXIT_STATUS, SOURCES, resolve

HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
LIST_PATH = HERE / "data" / "npr-top-100-sff.csv"


def _slug(text: str) -> str:
    return re.sub(r"\W+", "-", text.casefold()).strip("-") or "book"


def _progress(screen: Console, started: float):
    """A line for each source as it finishes."""
    before = {}  # per source, the counts of saved and sent requests at its last line

    def done(phase: str, name: str, result) -> None:
        saved, sent = before.get(name, (0, 0))
        before[name] = replies.reused[name], replies.asked[name]
        saved, sent = before[name][0] - saved, before[name][1] - sent
        what = "candidates" if phase == "search" else "similar books"
        line = f"  {time.monotonic() - started:5.1f}s  {name}: {len(result.results)} {what}"
        if saved:
            line += " (partly saved)" if sent else " (saved)"
        if result.error:
            line += f"  [yellow]{escape(result.error)}[/yellow]"
        screen.print(line, highlight=False)

    return done


def show_list(screen: Console, combined: dict, shown: int | None) -> None:
    books = combined["books"][:shown]
    table = Table(box=box.SIMPLE_HEAD, show_edge=False)
    for heading, side in (("#", "right"), ("Book", "left"), ("Author", "left"), ("Sites", "right"),
                          ("Rating standing", "right")):
        table.add_column(heading, justify=side, overflow="fold")
    for b in books:
        standing = "" if b["rating_standing"] is None else f"{b['rating_standing']}%"
        table.add_row(str(b["rank"]), escape(b["title"]), escape(", ".join(b["authors"])), str(b["site_count"]),
                      standing)
    screen.print(table)
    screen.print(f"Showing {len(books)} of {len(combined['books'])} books.", highlight=False)
    show_missing(screen, combined["sources"])


def show_missing(screen: Console, sources: dict) -> None:
    """Every site that added nothing to the list, and why, one line each."""
    missing = {name: info for name, info in sources.items() if not info["used"]}
    if not missing:
        return
    screen.print(f"\nNothing in this list from {len(missing)} of {len(sources)} sites:", highlight=False)
    for name, info in missing.items():
        reason = " ".join((info["note"] or info["error"] or "it listed no similar books").split())
        reason = re.sub(rf"^(search: )?{re.escape(name)}:? ", "", reason)  # the line already names the site
        screen.print(f"  {name}: {reason}", highlight=False, markup=False, soft_wrap=True)


def show_candidates(screen: Console, data: dict) -> None:
    screen.print("\nThe sites don't agree on the book. Their candidates:")
    for name, found in data["candidates"].items():
        screen.print(f"[bold]{name}[/bold]", highlight=False)
        if found["error"]:
            screen.print(f"  {escape(found['error'])}", highlight=False)
        for book in found["results"]:
            what = f"{book['title']} by {', '.join(book['authors']) or 'unknown author'}"
            screen.print(f"  --pick {escape(name)}={escape(book['id'])}  {escape(what)}", highlight=False)
    screen.print("\nRun again with an author (-a), or add one of these --pick options.")


def recommend(screen: Console, title: str, author: str | None, picks: dict, shown: int | None) -> int:
    """Look one book up, save everything, and show the combined list. Returns the exit status."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = RESULTS_DIR / _slug(title)
    log_path = Path(f"{stem}.log")
    started = time.monotonic()
    replies.reused.clear()
    replies.asked.clear()
    screen.print(f"\n[bold]{escape(title)}[/bold]{escape(f' by {author}') if author else ''}: asking "
                 f"{len(SOURCES)} sites...", highlight=False)
    # The sources describe everything they do on stderr; that goes to the log file.
    with open(log_path, "w", encoding="utf-8") as log, contextlib.redirect_stderr(log):
        data = resolve(title, author, picks, done=_progress(screen, started))
        Path(f"{stem}.result.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        combined = combine.combine(data) if data["book"] and data["results"] else None
    if combined is None:
        if data["status"] == "disagreement":
            show_candidates(screen, data)
        else:
            screen.print(f"No list: no agreed book. Details: {log_path}", highlight=False)
        return EXIT_STATUS[data["status"]] or 1
    Path(f"{stem}.combined.json").write_text(json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(f"{stem}.md").write_text(combine.readable(combined), encoding="utf-8")
    book = combined["book"]
    unsure = "" if data["confirmed"] else " (unconfirmed: only one site found it)"
    screen.print(f"\n{len(data['agreeing_sources'])} of {len(SOURCES)} sites have [bold]{escape(book['title'])}[/bold] "
                 f"by {escape(', '.join(book['authors']))}{unsure} ({time.monotonic() - started:.0f}s).",
                 highlight=False)
    show_list(screen, combined, shown)
    screen.print(f"Full list:  {stem}.md\nDetails:    {log_path}", highlight=False, soft_wrap=True)
    return 0


def random_books(path: Path, count: int, seed: int) -> list[tuple[str, str]]:
    """`count` (title, author) pairs of the list, chosen at random, in list order. The same seed repeats them."""
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    chosen = random.Random(seed).sample(rows, min(count, len(rows)))
    return [(r["lookup_title"], r["lookup_author"]) for r in sorted(chosen, key=lambda r: int(r["rank"]))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("title", nargs="*", help="book title")
    parser.add_argument("-a", "--author", help="author name, to narrow the search")
    parser.add_argument("--pick", action="append", default=[], metavar="source=id",
                        help="use the book with this id in this source; may be given once for each source")
    parser.add_argument("--random", type=int, metavar="N", help="instead of a title: N books from NPR's top 100")
    parser.add_argument("--seed", type=int, help="with --random: repeat an earlier choice")
    parser.add_argument("--top", type=int, default=25, help="books to show on screen (default 25)")
    parser.add_argument("--all", action="store_true", help="show every book on screen")
    parser.add_argument("--fresh", action="store_true", help="ask the sites again instead of using saved replies")
    args = parser.parse_args(argv)
    replies.FRESH = args.fresh
    title = " ".join(args.title).strip()
    if bool(title) == bool(args.random):
        parser.error("give a book title, or --random N")
    if args.random and (args.author or args.pick):
        parser.error("--random chooses the books, so leave out --author and --pick")
    names = [source.NAME for source in SOURCES]
    picks = {}
    for pick in args.pick:
        name, _, book_id = pick.partition("=")
        if name not in names or not book_id or name in picks:
            parser.error(f"--pick must be source=id, once each, with a source from {', '.join(names)}: {pick!r}")
        picks[name] = book_id
    screen = Console(file=sys.stdout)
    shown = None if args.all else args.top
    if title:
        return recommend(screen, title, args.author, picks, shown)
    seed = random.randrange(100000) if args.seed is None else args.seed
    books = random_books(LIST_PATH, args.random, seed)
    screen.print(f"{len(books)} books from NPR's list, seed {seed}.", highlight=False)
    failed = 0
    for number, (title, author) in enumerate(books, 1):
        screen.print(f"\n===== {number} of {len(books)}", highlight=False)
        try:
            failed += recommend(screen, title, author, {}, shown) != 0
        except Exception as error:  # one book failing must not lose the rest
            failed += 1
            screen.print(f"{title} failed: {type(error).__name__}: {error}", markup=False)
    screen.print(f"\n{len(books) - failed} of {len(books)} books gave a list.", highlight=False)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
