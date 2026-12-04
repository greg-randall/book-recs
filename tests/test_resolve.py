"""Offline tests with fake source objects. No real source module is searched."""

import json
import sys

import pytest

import resolve as resolve_module
import sources
from book import Book, SearchResult, SimilarResult
from resolve import main, resolve


def book(book_id, title, *authors, rank=1):
    return Book(rank=rank, id=book_id, title=title, authors=list(authors))


def phm(book_id):
    return book(book_id, "Project Hail Mary", "Andy Weir")


def summary(book_id):
    return book(book_id, "Summary of Project Hail Mary", "Quick Reads")


def martian(book_id):
    return book(book_id, "The Martian", "Andy Weir")


class FakeSource:
    def __init__(self, name, *candidates, error=None, raises=None, similar_raises=None):
        self.NAME = name
        self.candidates = list(candidates)
        for rank, candidate in enumerate(self.candidates, 1):
            candidate.rank = rank
        self.error, self.raises, self.similar_raises = error, raises, similar_raises
        self.searched = []
        self.asked_similar = []

    def search(self, title, author=None):
        self.searched.append((title, author))
        if self.raises:
            raise self.raises
        return SearchResult(source=self.NAME, error=self.error, results=list(self.candidates))

    def similar_to(self, book_id, matched=None):
        self.asked_similar.append((book_id, matched))
        if self.similar_raises:
            raise self.similar_raises
        return SimilarResult(source=self.NAME, matched=matched,
                             results=[book(f"{self.NAME}-like-{book_id}", f"Like it on {self.NAME}", "Someone")])


def matched_ids(output):
    return {name: (r["seed"]["matched"] or {}).get("id") for name, r in output["results"].items()}


def test_two_of_three_agree():
    sources = [FakeSource("one", phm("1")), FakeSource("two", phm("2")),
               FakeSource("three", summary("30"), phm("3"))]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["status"] == "agreed"
    assert output["confirmed"] is True
    assert output["agreeing_sources"] == ["one", "two", "three"]
    assert output["book"] == {"title": "Project Hail Mary", "authors": ["Andy Weir"]}
    assert output["asked"] == {"title": "Project Hail Mary", "author": None}
    assert matched_ids(output) == {"one": "1", "two": "2", "three": "3"}
    for source, own in zip(sources, ["1", "2", "3"]):
        [(book_id, matched)] = source.asked_similar
        assert book_id == own and matched.id == own and matched.authors == ["Andy Weir"]
    assert output["results"]["three"]["seed"]["asked"] == output["asked"]
    assert [b["id"] for b in output["candidates"]["three"]["results"]] == ["30", "3"]


def test_source_without_the_book():
    third = FakeSource("three", summary("30"))
    output = resolve("Project Hail Mary", sources=[FakeSource("one", phm("1")), FakeSource("two", phm("2")), third])
    assert output["status"] == "agreed"
    assert output["agreeing_sources"] == ["one", "two"]
    assert "three" in output["results"]["three"]["error"]
    assert "1 search candidates" in output["results"]["three"]["error"]
    assert output["results"]["three"]["seed"]["matched"] is None
    assert output["results"]["three"]["results"] == []
    assert third.asked_similar == []


def test_shared_sequels_ignored():
    sources = [FakeSource(name, phm(f"{name}-p"), martian(f"{name}-m")) for name in ("one", "two", "three")]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["status"] == "agreed"
    assert output["book"]["title"] == "Project Hail Mary"
    assert matched_ids(output) == {"one": "one-p", "two": "two-p", "three": "three-p"}


def test_no_agreement():
    sources = [FakeSource("one", book("1", "Gone", "Michael Grant"), book("11", "Gone", "Lisa Gardner")),
               FakeSource("two", book("2", "Gone", "Lisa Gardner")),
               FakeSource("three", book("3", "Gone", "Mo Hayder"))]
    output = resolve("Gone", sources=sources)
    assert output["status"] == "disagreement"
    assert output["confirmed"] is False
    assert output["book"] is None
    assert output["agreeing_sources"] == []
    assert output["results"] == {}
    assert list(output["candidates"]) == ["one", "two", "three"]
    assert [b["id"] for b in output["candidates"]["one"]["results"]] == ["1", "11"]
    assert all(s.asked_similar == [] for s in sources)


def test_two_against_two():
    sources = [FakeSource("one", phm("1")), FakeSource("two", phm("2")),
               FakeSource("three", martian("3")), FakeSource("four", martian("4"))]
    output = resolve("x", sources=sources)
    assert output["status"] == "disagreement"
    assert output["results"] == {}


def test_one_responds():
    sources = [FakeSource("one", error="one HTTP 500: broken"), FakeSource("two", summary("20"), phm("2")),
               FakeSource("three", error="three request failed: timeout")]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["status"] == "unconfirmed"
    assert output["confirmed"] is False
    assert output["agreeing_sources"] == ["two"]
    assert output["book"] == {"title": "Project Hail Mary", "authors": ["Andy Weir"]}
    assert output["results"]["two"]["error"] is None
    assert output["results"]["two"]["seed"]["matched"]["id"] == "2"
    assert "HTTP 500: broken" in output["results"]["one"]["error"]
    assert "timeout" in output["results"]["three"]["error"]
    assert output["candidates"]["one"]["error"] == "one HTTP 500: broken"


def test_one_has_a_candidate_by_the_author():
    sources = [FakeSource("one", phm("1")), FakeSource("two", summary("20")), FakeSource("three")]
    output = resolve("Project Hail Mary", "Weir", sources=sources)
    assert output["status"] == "unconfirmed"
    assert output["agreeing_sources"] == ["one"]
    assert "none of the 1 search results is by Weir" in output["results"]["two"]["error"]
    assert "no search results" in output["results"]["three"]["error"]


def test_nothing():
    sources = [FakeSource("one", error="one HTTP 500: broken"), FakeSource("two"), FakeSource("three")]
    output = resolve("Nothing", sources=sources)
    assert output["status"] == "failed"
    assert output["confirmed"] is False
    assert output["book"] is None
    assert output["agreeing_sources"] == []
    assert "HTTP 500: broken" in output["results"]["one"]["error"]
    assert "no search results" in output["results"]["two"]["error"]
    assert all(s.asked_similar == [] for s in sources)


def test_author_filter():
    sources = [FakeSource("one", summary("10"), phm("1")), FakeSource("two", phm("2")),
               FakeSource("three", summary("30"), martian("3m"), phm("3"))]
    output = resolve("Project Hail Mary", "Andy Weir", sources=sources)
    assert sources[0].searched == [("Project Hail Mary", "Andy Weir")]
    # "three" votes for The Martian, its first book by the author, and still joins the agreed book.
    assert output["status"] == "agreed"
    assert matched_ids(output) == {"one": "1", "two": "2", "three": "3"}


def test_author_filter_changes_the_vote():
    sources = [FakeSource("one", summary("10"), phm("1")), FakeSource("two", summary("20"), martian("2"))]
    assert resolve("Hail", sources=sources)["status"] == "agreed"
    assert resolve("Hail", "Andy Weir", sources=sources)["status"] == "disagreement"


def test_short_title_matches_one_subtitle():
    long = "Sapiens: A Brief History of Humankind"
    sources = [FakeSource("one", book("1", "Sapiens", "Yuval Noah Harari")),
               FakeSource("two", book("2", long, "Yuval Noah Harari")),
               FakeSource("three", book("30", "Sapiens: A Graphic History", "Yuval Noah Harari"),
                          book("3", long, "Yuval Noah Harari"))]
    output = resolve("Sapiens", sources=sources[:2])
    assert output["status"] == "agreed"
    assert output["book"]["title"] == long
    assert matched_ids(output) == {"one": "1", "two": "2"}


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0)])
def test_short_title_between_two_subtitles_is_ambiguous(order):
    titles = ["Dune", "Dune: Messiah", "Dune: The Graphic Novel"]
    sources = [FakeSource(f"s{i}", book(str(i), titles[i], "Frank Herbert")) for i in order]
    assert resolve("Dune", sources=sources)["status"] == "disagreement"


def herbert(book_id, title):
    return book(book_id, title, "Frank Herbert")


def titled(*lists):
    """One source per list of titles, named s0, s1...; a book's id is "<source>-<position>"."""
    return [FakeSource(f"s{i}", *[herbert(f"{i}-{j}", title) for j, title in enumerate(titles)])
            for i, titles in enumerate(lists)]


def test_two_exact_votes_beat_ambiguous_subtitles():
    sources = titled(["Dune"], ["Dune: Messiah"], ["Dune"], ["Dune: The Graphic Novel"], ["Dune"])
    output = resolve("Dune", sources=sources)
    assert output["status"] == "agreed"
    assert output["book"]["title"] == "Dune"
    assert output["agreeing_sources"] == ["s0", "s2", "s4"]
    for name in ("s1", "s3"):
        assert "does not have the agreed book" in output["results"][name]["error"]
        assert output["results"][name]["seed"]["matched"] is None
    assert sources[1].asked_similar == [] and sources[3].asked_similar == []


def test_ambiguous_short_title_still_joins_the_same_title():
    sources = titled(["Dune"], ["Dune"], ["Dune: Messiah", "DUNE"], ["Dune: The Graphic Novel"],
                     ["Dune: Deluxe Edition"])
    output = resolve("Dune", sources=sources)
    assert output["agreeing_sources"] == ["s0", "s1", "s2"]
    assert matched_ids(output)["s2"] == "2-1"


def test_one_subtitled_form_in_the_votes_still_joins():
    output = resolve("Dune", sources=titled(["Dune"], ["Dune"], ["Dune: Deluxe Edition"]))
    assert output["agreeing_sources"] == ["s0", "s1", "s2"]


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1)])
def test_titles_listed_apart_are_not_merged(order):
    sources = titled(["Dune", "Dune: Messiah"], ["Dune", "Dune: Messiah"], ["Dune: Messiah", "Dune"])
    output = resolve("Dune", sources=[sources[i] for i in order])
    assert output["status"] == "agreed"
    assert output["book"]["title"] == "Dune"
    assert matched_ids(output) == {"s0": "0-0", "s1": "1-0", "s2": "2-1"}


def test_two_against_two_listed_apart_is_a_disagreement():
    sources = titled(["Dune", "Dune: Messiah"], ["Dune"], ["Dune: Messiah"], ["Dune: Messiah"])
    assert resolve("Dune", sources=sources)["status"] == "disagreement"


def test_two_against_two_never_listed_apart_agrees():
    output = resolve("Dune", sources=titled(["Dune"], ["Dune"], ["Dune: Messiah"], ["Dune: Messiah"]))
    assert output["status"] == "agreed"
    assert output["agreeing_sources"] == ["s0", "s1", "s2", "s3"]


@pytest.mark.parametrize("voted, other", [("Dune", "Dune: Messiah"), ("Dune: Messiah", "Dune")])
def test_joining_refuses_titles_listed_apart(voted, other):
    # The fourth source's vote is another book, so only its candidates show the two titles are separate.
    sources = titled([voted], [voted], [voted], ["Emma", "Dune", "Dune: Messiah"], [other])
    output = resolve("Emma", sources=sources)
    assert output["status"] == "agreed"
    assert output["agreeing_sources"] == ["s0", "s1", "s2", "s3"]
    assert "does not have the agreed book" in output["results"]["s4"]["error"]


def test_listed_apart_by_another_author_still_merges():
    sources = titled(["Dune"], ["Dune: Messiah"])
    sources.append(FakeSource("other", book("a", "Dune", "Someone Else"), book("b", "Dune: Messiah", "Someone Else")))
    output = resolve("Dune", sources=sources)
    assert output["status"] == "agreed"
    assert output["agreeing_sources"] == ["s0", "s1"]


@pytest.mark.parametrize("lists", [
    (["Dune", "Dune: Messiah"], ["Dune: Messiah"]),
    (["Dune"], ["Dune: Messiah"], ["Dune: The Graphic Novel"]),
])
def test_pick_joins_follow_the_same_title_rules(lists):
    sources = titled(*lists)
    output = resolve("Dune", picks={"s0": "0-0"}, sources=sources)
    assert output["agreeing_sources"] == ["s0"]


def test_joining_uses_every_agreeing_author():
    sources = [FakeSource("one", book("1", "Good Omens", "Neil Gaiman")),
               FakeSource("two", book("2", "Good Omens", "Neil Gaiman", "Terry Pratchett")),
               FakeSource("three", book("30", "Mort", "Terry Pratchett"), book("3", "Good Omens", "Terry Pratchett"))]
    output = resolve("Good Omens", sources=sources)
    assert output["agreeing_sources"] == ["one", "two", "three"]


def test_pick():
    sources = [FakeSource("goodreads", book("1", "Gone", "Michael Grant"), book("11", "Gone", "Lisa Gardner")),
               FakeSource("audible", book("2", "Gone", "Mo Hayder"), book("22", "Gone", "Lisa Gardner")),
               FakeSource("hardcover", book("3", "Gone", "Mo Hayder"))]
    output = resolve("Gone", picks={"goodreads": "11"}, sources=sources)
    assert output["status"] == "agreed"
    assert output["confirmed"] is True
    assert output["book"] == {"title": "Gone", "authors": ["Lisa Gardner"]}
    assert output["agreeing_sources"] == ["goodreads", "audible"]
    assert matched_ids(output) == {"goodreads": "11", "audible": "22", "hardcover": None}
    assert "does not have" in output["results"]["hardcover"]["error"]


def test_two_picks_each_keep_their_id():
    sources = [FakeSource("one", book("1", "Project Hail Mary", "Andy Weir")),
               FakeSource("two", book("2", "Der Astronaut", "Andy Weir")),
               FakeSource("three", book("3", "Der Astronaut", "Andy Weir"))]
    output = resolve("x", picks={"two": "2", "one": "1"}, sources=sources)
    assert output["book"]["title"] == "Project Hail Mary"
    assert matched_ids(output) == {"one": "1", "two": "2", "three": "3"}


def test_pick_not_among_candidates():
    sources = [FakeSource("one", phm("1"), error="one: page 2 failed"), FakeSource("two", phm("2"))]
    output = resolve("x", picks={"one": "999"}, sources=sources)
    assert output["status"] == "failed"
    assert output["book"] is None
    assert "999" in output["results"]["one"]["error"]
    assert "page 2 failed" in output["results"]["one"]["error"]
    assert [b["id"] for b in output["candidates"]["two"]["results"]] == ["2"]
    assert all(s.asked_similar == [] for s in sources)


def test_pick_unknown_source():
    source = FakeSource("one", phm("1"))
    with pytest.raises(ValueError, match="nowhere"):
        resolve("x", picks={"nowhere": "1"}, sources=[source])
    assert source.searched == []


def test_source_raises():
    sources = [FakeSource("one", raises=ValueError("bad reply")), FakeSource("two", phm("2")),
               FakeSource("three", phm("3"))]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["status"] == "agreed"
    assert output["candidates"]["one"] == {"source": "one", "error": "one: ValueError: bad reply", "results": []}
    assert "ValueError: bad reply" in output["results"]["one"]["error"]


def test_similar_to_raises():
    sources = [FakeSource("one", phm("1"), similar_raises=KeyError("edges")), FakeSource("two", phm("2"))]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["status"] == "agreed"
    assert "one: KeyError" in output["results"]["one"]["error"]
    assert output["results"]["one"]["seed"]["matched"]["id"] == "1"
    assert output["results"]["two"]["error"] is None


def test_partial_search_error_stays_in_results():
    sources = [FakeSource("one", phm("1"), error="one: half the list"), FakeSource("two", phm("2")),
               FakeSource("three", summary("3"), error="three: cut off")]
    output = resolve("Project Hail Mary", sources=sources)
    assert output["agreeing_sources"] == ["one", "two"]
    assert output["results"]["one"]["error"] == "search: one: half the list"
    assert output["results"]["one"]["returned"] == 1
    assert "search: three: cut off" in output["results"]["three"]["error"]
    assert "does not have" in output["results"]["three"]["error"]


def test_default_sources():
    names = [s.NAME for s in resolve_module.SOURCES]
    assert names == ["audible", "goodreads", "hardcover", "librarything", "readow", "tastedive", "whatshouldireadnext"]


def test_a_new_scraper_file_is_searched(tmp_path, monkeypatch, capsys):
    (tmp_path / "zz_new.py").write_text("NAME = 'zz'\nsearch = similar_to = print\n")
    (tmp_path / "zz_broken.py").write_text("raise RuntimeError('boom')\n")
    monkeypatch.setattr(sources, "__path__", [*sources.__path__, str(tmp_path)])
    assert [s.NAME for s in sources.discover()][-1] == "zz"
    assert "zz_broken.py could not be loaded" in capsys.readouterr().err
    sys.modules.pop("sources.zz_new", None)


def run_main(monkeypatch, capsys, argv, *sources):
    monkeypatch.setattr(resolve_module, "SOURCES", list(sources))
    status = main(argv)
    captured = capsys.readouterr()
    return status, json.loads(captured.out), captured.err


def test_main_agreed(monkeypatch, capsys):
    status, output, err = run_main(monkeypatch, capsys, ["Project", "Hail", "Mary", "-a", "Andy Weir"],
                                   FakeSource("one", phm("1")), FakeSource("two", phm("2")))
    assert status == 0
    assert output["asked"] == {"title": "Project Hail Mary", "author": "Andy Weir"}
    for step in ("one: search starting", "one: search finished", "two: similar books starting",
                 "two: similar books finished"):
        assert step in err


def test_main_unconfirmed(monkeypatch, capsys):
    status, output, _ = run_main(monkeypatch, capsys, ["x"], FakeSource("one", phm("1")))
    assert (status, output["status"]) == (0, "unconfirmed")


def test_main_disagreement(monkeypatch, capsys):
    many = [book(f"id-{i}", f"Gone {i}", "Writer") for i in range(30)]
    status, output, err = run_main(monkeypatch, capsys, ["Gone"], FakeSource("one", *many),
                                   FakeSource("two", martian("m2"), error="two: cut off"))
    assert (status, output["status"]) == (2, "disagreement")
    assert all(f"--pick one=id-{i} " in err for i in range(30))
    assert "--pick two=m2 " in err
    assert "two: cut off" in err
    assert "--pick source=id" in err


def test_main_failed_and_pick(monkeypatch, capsys):
    status, output, err = run_main(monkeypatch, capsys, ["x"], FakeSource("one", error="one: down"))
    assert (status, output["status"]) == (1, "failed")
    assert "one: down" in err
    status, output, _ = run_main(monkeypatch, capsys, ["x", "--pick", "one=a=b"],
                                 FakeSource("one", phm("a=b")), FakeSource("two", martian("2")))
    assert (status, output["status"]) == (0, "agreed")
    assert output["results"]["one"]["seed"]["matched"]["id"] == "a=b"


@pytest.mark.parametrize("argv", [[], ["x", "--pick", "one"], ["x", "--pick", "=1"], ["x", "--pick", "one="],
                                  ["x", "--pick", "nowhere=1"], ["x", "--pick", "one=1", "--pick", "one=2"]])
def test_main_bad_arguments(monkeypatch, capsys, argv):
    source = FakeSource("one", phm("1"))
    monkeypatch.setattr(resolve_module, "SOURCES", [source])
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    assert stopped.value.code == 2
    assert capsys.readouterr().out == ""
    assert source.searched == []


def test_largest_group_wins():
    titles = ["Dune", "Dune", "Dune", "Emma", "Emma"]
    sources = [FakeSource(f"s{i}", book(f"b{i}", t, "A")) for i, t in enumerate(titles)]
    out = resolve("x", sources=sources)
    assert out["status"] == "agreed" and out["book"]["title"] == "Dune"
    assert out["agreeing_sources"] == ["s0", "s1", "s2"]


def test_two_votes_out_of_five_is_not_enough():
    titles = ["Gone", "Gone", "Gone Girl", "Gone Before Goodbye", "Gone with the Wind"]
    sources = [FakeSource(f"s{i}", book(f"b{i}", t, "A")) for i, t in enumerate(titles)]
    assert resolve("x", sources=sources)["status"] == "disagreement"
