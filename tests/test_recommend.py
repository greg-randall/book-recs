"""Offline tests for the recommend command. All the data is made up."""

import threading

import pytest

import combine
import recommend
import resolve
from book import Book, SearchResult, SimilarResult


class Site:
    def __init__(self, name, meet=None, found=True):
        self.NAME, self.meet, self.found = name, meet, found

    def search(self, title, author=None):
        if self.meet:
            self.meet.wait(timeout=5)  # only passes if the other site is searching at the same time
        print(f"noise from {self.NAME}", file=__import__("sys").stderr)
        books = [Book(rank=1, id="1", title=title, authors=["Ann Writer"])] if self.found else []
        return SearchResult(source=self.NAME, results=books)

    def similar_to(self, book_id, matched=None):
        if self.meet:
            self.meet.wait(timeout=5)
        books = [Book(rank=1, id="s", title="Another [One]", authors=["Bo Author"])]
        return SimilarResult(source=self.NAME, matched=matched, results=books)


def test_sites_are_asked_at_the_same_time_and_kept_in_order():
    meet = threading.Barrier(2)
    seen = []
    data = resolve.resolve("T", sources=[Site("a", meet), Site("b", meet)],
                           done=lambda phase, name, result: seen.append((phase, name, result.error)))
    assert list(data["results"]) == ["a", "b"] and list(data["candidates"]) == ["a", "b"]
    assert sorted(seen) == [(phase, name, None) for phase in ("search", "similar") for name in "ab"]


@pytest.fixture
def sites(tmp_path, monkeypatch):
    chosen = [Site("a"), Site("b")]
    monkeypatch.setattr(resolve, "SOURCES", chosen)
    monkeypatch.setattr(recommend, "SOURCES", chosen)
    monkeypatch.setattr(recommend, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(combine.combine, "__defaults__", (tmp_path / "ratings.json",))
    return chosen


def test_the_list_is_shown_and_the_rest_saved(sites, tmp_path, capsys):
    assert recommend.main(["The", "Seed"]) == 0
    out, err = capsys.readouterr()
    assert "Another [One]" in out and "Showing 1 of 1 books" in out and '{"' not in out
    assert "noise" not in out + err and "noise from a" in (tmp_path / "the-seed.log").read_text()
    assert {p.name for p in tmp_path.glob("the-seed.*")} == {
        "the-seed.log", "the-seed.md", "the-seed.result.json", "the-seed.combined.json"}


def test_a_book_nobody_finds(sites, capsys):
    for site in sites:
        site.found = False
    assert recommend.main(["Nothing"]) == 1 and "No list" in capsys.readouterr().out


def test_random_books_repeat_with_a_seed():
    assert recommend.random_books(recommend.LIST_PATH, 3, 7) == recommend.random_books(recommend.LIST_PATH, 3, 7)
    assert len(recommend.random_books(recommend.LIST_PATH, 500, 1)) == 100


@pytest.mark.parametrize("argv", [
    [], ["Dune", "--random", "2"], ["--random", "2", "-a", "x"], ["Dune", "--pick", "z=1"]])
def test_bad_arguments(sites, argv):
    with pytest.raises(SystemExit):
        recommend.main(argv)


def test_sites_that_add_nothing_are_listed_with_the_reason(sites, capsys):
    broken, empty = Site("broken"), Site("empty")
    broken.search = lambda title, author=None: SearchResult(source="broken", error="broken: no token:\n set [KEY]")
    empty.similar_to = lambda book_id, matched=None: SimilarResult(source="empty", matched=matched)
    sites += [broken, empty]
    assert recommend.main(["The", "Seed"]) == 0
    out = capsys.readouterr().out.split("Nothing in this list from 2 of 4 sites:")[1]
    assert "broken: no token: set [KEY]" in out and "empty: it listed no similar books" in out
