"""Offline tests for combining the sites' lists. All the data is made up."""

import json

import pytest

import combine
from book import Book, SearchResult, SimilarResult

SEED = Book(rank=1, id="seed", title="The Seed", authors=["Ann Writer"])


def book(title, author="Bo Author", **fields):
    return Book(rank=0, id=title, title=title, authors=[author] if author else [], **fields)


def saved(lists, title_only=None, candidates=None):
    """The output of resolve.py for these lists of books, by site."""
    results = {}
    for site, books in lists.items():
        for rank, b in enumerate(books, 1):
            b.rank = rank
        results[site] = SimilarResult(source=site, matched=SEED, results=books).to_dict()
    for site, shared in (title_only or {}).items():
        results[site].update(matched_on_title_only=True, shared_with_others=shared)
    found = {site: SearchResult(source=site, results=(candidates or {}).get(site, [])).to_dict() for site in results}
    return {"status": "agreed", "book": {"title": SEED.title, "authors": SEED.authors}, "candidates": found,
            "results": results}


def run(data, tmp_path):
    return combine.combine(data, tmp_path / "ratings.json")


def titles(combined):
    return [b["title"] for b in combined["books"]]


def test_two_low_places_beat_one_top_place(tmp_path):
    filler = [book(f"Filler {i}") for i in range(49)]
    other = [book(f"Other {i}") for i in range(49)]
    data = saved({"a": [book("Top"), *filler[:48], book("Shared")], "b": [*other, book("Shared")]})
    result = run(data, tmp_path)
    assert titles(result)[0] == "Shared"
    first = result["books"][0]
    assert first["site_count"] == 2 and first["average_position"] == 50
    assert {s: e["position"] for s, e in first["sites"].items()} == {"a": 50, "b": 50}


def test_more_sites_beat_a_better_place_and_then_average_place_decides(tmp_path):
    one = [book(f"A{i}") for i in range(99)]
    two = [book(f"B{i}") for i in range(99)]
    data = saved({"a": [book("Top"), *one[:98], book("Deep")], "b": [*two, book("Deep")]})
    assert titles(run(data, tmp_path))[0] == "Deep"  # 100th on two sites beats first on one
    data = saved({"a": [book("Later"), book("Sooner")], "b": [book("Sooner"), book("x"), book("y"), book("Later")]})
    assert titles(run(data, tmp_path))[:2] == ["Sooner", "Later"]


def test_editions_in_one_site_count_once_and_are_kept(tmp_path):
    result = run(saved({"a": [book("Dune"), book("Dune (Deluxe)")]}), tmp_path)
    [only] = result["books"]
    assert only["average_position"] == 1
    assert [o["title"] for o in only["sites"]["a"]["other_entries"]] == ["Dune (Deluxe)"]


def test_same_title_by_another_author_stays_apart(tmp_path):
    result = run(saved({"a": [book("Gone", "One Person")], "b": [book("Gone", "Two Person")]}), tmp_path)
    assert len(result["books"]) == 2


def test_a_subtitle_left_off_joins_when_unambiguous(tmp_path):
    result = run(saved({"a": [book("Sapiens")], "b": [book("Sapiens: A Brief History")]}), tmp_path)
    assert len(result["books"]) == 1


@pytest.mark.parametrize("lists", [
    {"a": [book("Four")], "b": [book("Four: The Lost Files: Zero Hour")]},
    {"a": [book("Dune")], "b": [book("Dune: House Atreides")], "c": [book("Dune: House Corrino")]},
    {"a": [book("Dune"), book("Dune: House Atreides")]}])
def test_a_subtitle_does_not_join_when_it_could_be_another_book(tmp_path, lists):
    result = run(saved(lists), tmp_path)
    assert len(result["books"]) == sum(map(len, lists.values()))


def test_the_asked_book_is_left_out_and_reported(tmp_path):
    ours = [book(title, "Ann Writer") for title in ("The Seed", "La Semilla", "The Seed: Part Two")]
    lists = {"a": [*ours, book("The Seed", "Someone Else")]}
    candidates = {"a": [Book(rank=1, id="seed", title="The Seed", authors=["Ann Writer"],
                             alternative_titles=["La Semilla"])]}
    result = run(saved(lists, candidates=candidates), tmp_path)
    assert result["removed_as_the_asked_book"] == ["a #1: The Seed", "a #2: La Semilla"]
    assert sorted(titles(result)) == ["The Seed", "The Seed: Part Two"]


def test_a_title_only_list_that_shares_nothing_is_left_out(tmp_path):
    data = saved({"a": [book("One")], "t": [book("Self Help", None)]}, title_only={"t": 0})
    result = run(data, tmp_path)
    assert titles(result) == ["One"]
    assert result["sources"]["t"]["used"] is False and "left out" in result["sources"]["t"]["note"]


def test_a_title_only_list_that_shares_a_book_joins_by_title(tmp_path):
    data = saved({"a": [book("One (Saga, #1)")], "t": [book("One", None), book("Two", None)]}, title_only={"t": 1})
    result = run(data, tmp_path)
    assert [(b["title"], b["authors"], b["site_count"]) for b in result["books"]] == [
        ("One (Saga, #1)", ["Bo Author"], 2), ("Two", [], 1)]


def test_a_title_with_two_possible_books_is_not_guessed(tmp_path):
    data = saved({"a": [book("Gone", "One Person")], "b": [book("Gone", "Two Person")], "t": [book("Gone", None)]},
                 title_only={"t": 1})
    result = run(data, tmp_path)
    assert len(result["books"]) == 3 and "2 books have that title" in result["notes"][0]


def test_site_values_stay_labelled(tmp_path):
    data = saved({"a": [book("One", rating=4.0, year=2001)], "b": [book("One", year=2005, genres=["X"])]})
    sites = run(data, tmp_path)["books"][0]["sites"]
    assert (sites["a"]["year"], sites["b"]["year"], sites["b"]["genres"]) == (2001, 2005, ["X"])
    assert "raw" not in sites["a"]


def story(rating, count):
    return {"rating": {"story_distribution": {"average_rating": rating, "num_ratings": count}}}


def test_audible_compares_the_story_rating(tmp_path):
    data = saved({"audible": [book("One", rating=5.0, ratings_count=10, raw=story(3.0, 8))]})
    entry = run(data, tmp_path)["books"][0]["sites"]["audible"]
    assert (entry["story_rating"], entry["story_ratings_count"], entry["rating"]) == (3.0, 8, 5.0)
    assert combine.site_rating("audible", {"rating": 5.0, "ratings_count": 10, "raw": {}}) is None


def test_few_ratings_are_pulled_toward_typical(tmp_path):
    books = [book("Thin", rating=5.0, ratings_count=1), book("Solid", rating=4.6, ratings_count=1000),
             book("Middling", rating=3.5, ratings_count=1000), book("Poor", rating=2.0, ratings_count=1000),
             book("Unrated")]
    result = run(saved({"goodreads": books}), tmp_path)
    standing = {b["title"]: b["rating_standing"] for b in result["books"]}
    assert standing["Solid"] > standing["Thin"] > standing["Poor"]
    assert standing["Unrated"] is None
    assert titles(result) == ["Thin", "Solid", "Middling", "Poor", "Unrated"]  # ratings don't change the order


def test_the_pool_grows_across_runs(tmp_path):
    run(saved({"goodreads": [book("One", rating=4.0, ratings_count=5)]}), tmp_path)
    later = [book("One", rating=4.5, ratings_count=9), book("Two", rating=3.0, ratings_count=5)]
    result = run(saved({"goodreads": later}), tmp_path)
    assert result["rating_pool"] == {"goodreads": 2}
    assert json.loads((tmp_path / "ratings.json").read_text())["goodreads"]["One"] == [4.5, 9]


def test_main_writes_json_and_a_readable_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(combine, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(combine.combine, "__defaults__", (tmp_path / "ratings.json",))
    path = tmp_path / "r.json"
    path.write_text(json.dumps(saved({"a": [book("A | B")]})), encoding="utf-8")
    assert combine.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["books"][0]["title"] == "A | B"
    text = (tmp_path / "results" / "the-seed.md").read_text(encoding="utf-8")
    assert "| 1 | A \\| B |" in text and "**a** #1" in text


@pytest.mark.parametrize("content", ['{"status": "disagreement", "book": null, "results": {}}', "not json"])
def test_main_reports_a_result_it_cannot_use(tmp_path, capsys, content):
    path = tmp_path / "r.json"
    path.write_text(content, encoding="utf-8")
    assert combine.main([str(path)]) == 1 and "combine:" in capsys.readouterr().err


def test_author_spellings_join_but_different_middle_names_do_not(tmp_path):
    lists = {"a": [book("Frankenstein", "Mary Shelley"), book("Schrodinger", "Robert Anton Wilson")],
             "b": [book("Frankenstein", "Mary Wollstonecraft Shelley"), book("Schrodinger", "Robert Charles Wilson")]}
    result = run(saved(lists), tmp_path)
    assert sorted((b["title"], b["site_count"]) for b in result["books"]) == [
        ("Frankenstein", 2), ("Schrodinger", 1), ("Schrodinger", 1)]
