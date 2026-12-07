"""Offline tests.

The fixtures are real replies for "Project Hail Mary" (saved 2026-12-03), with only some of the books kept.
"""

import copy
import json
from pathlib import Path

import pytest

from book import Book
from sources import audible
from sources.common import SourceError
from tests.helpers import saved_json

FIXTURES = Path(__file__).parent / "fixtures"
SEED = "B08G9PRS1K"
GROUPS = "contributors,media,product_attrs,product_desc,product_extended_attrs,series,category_ladders,rating"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def search_reply():
    return fixture("audible_search.json")


def similar_reply():
    return fixture("audible_similar.json")


def products(count):
    return {"similar_products": [{"asin": f"A{n}", "title": f"T{n}"} for n in range(1, count + 1)]}


def one(**fields):
    return {"similar_products": [{"asin": "A1", "title": "T", **fields}]}


def only_book(**fields):
    result = audible.similar_to(SEED, client=FakeClient(one(**fields)))
    assert result.error is None
    return result.results[0]


class FakeClient:
    """Hands out the given replies in order. An exception among them is raised."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def get_json(self, url, params=None, headers=None):
        self.calls.append((url, copy.deepcopy(params), headers))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def config(monkeypatch):
    settings = {"domain": ".com", "search_results": 10, "similar_results": 10, "impersonate": "chrome",
                "max_similar": 50, "delay_seconds": 0}
    whole = {"audible": settings, "timeout_seconds": 7}
    monkeypatch.setattr(audible, "load_config", lambda: whole)
    monkeypatch.setattr(audible, "_look_up", lambda *a: None)  # tested on its own below
    return settings


REAL_LOOK_UP = audible._look_up


def test_a_run_by_id_names_the_book(monkeypatch):
    monkeypatch.setattr(audible, "_look_up", REAL_LOOK_UP)
    product = {"product": {"asin": SEED, "title": "Named", "language": "english",
                           "product_images": {"500": "u500", "1024": "u1024"}}}
    result = audible.similar_to(SEED, client=FakeClient(products(1), product))
    assert (result.matched.title, result.matched.language, result.matched.cover_url) == ("Named", "en", "u1024")
    result = audible.similar_to(SEED, client=FakeClient(products(1), SourceError("no such thing")))
    assert result.error is None and result.matched.title is None and len(result.results) == 1


def test_name():
    assert audible.NAME == "audible"


def test_search_request_and_candidates(capsys):
    client = FakeClient(search_reply())
    result = audible.search("Project Hail Mary", "Andy Weir", client=client)
    assert result.source == "audible" and result.error is None
    assert [(b.rank, b.id) for b in result.results] == [(1, SEED), (2, "B0B7ZK5B2D")]
    first = result.results[0]
    assert (first.title, first.authors, first.narrators) == ("Project Hail Mary", ["Andy Weir"], ["Ray Porter"])
    assert first.description.startswith("THE #1 NEW YORK TIMES BESTSELLER") and "<" not in first.description
    assert client.calls == [("https://api.audible.com/1.0/catalog/products", {
        "keywords": "Project Hail Mary Andy Weir", "num_results": 10, "products_sort_by": "Relevance",
        "response_groups": GROUPS}, None)]
    captured = capsys.readouterr()
    assert captured.out == "" and "searching" in captured.err


def test_search_without_author_and_with_another_domain(config):
    config["domain"] = ".co.uk"
    client = FakeClient(search_reply())
    result = audible.search("Dune", client=client)
    url, params, _ = client.calls[0]
    assert url == "https://api.audible.co.uk/1.0/catalog/products" and params["keywords"] == "Dune"
    assert result.results[0].url == f"https://www.audible.co.uk/pd/{SEED}"


def test_a_full_search_page_is_reported_as_the_configured_limit(config, capsys):
    config["search_results"] = 2
    result = audible.search("x", client=FakeClient(search_reply()))
    assert len(result.results) == 2
    assert "search_results=2" in capsys.readouterr().err


def test_similar_request(capsys):
    client = FakeClient(similar_reply())
    result = audible.similar_to(SEED, client=client)
    assert client.calls == [(f"https://api.audible.com/1.0/catalog/products/{SEED}/sims",
                             {"num_results": 50, "response_groups": GROUPS}, None)]
    assert result.source == "audible" and result.error is None and result.available is None
    assert [b.rank for b in result.results] == [1, 2, 3]
    captured = capsys.readouterr()
    assert captured.out == "" and "fetching" in captured.err and "3" in captured.err


def test_an_id_cannot_change_the_request_path():
    client = FakeClient(products(0))
    audible.similar_to("a/b?c", client=client)
    assert client.calls[0][0].endswith("/catalog/products/a%2Fb%3Fc/sims")


def test_full_product_maps():
    book = audible.similar_to(SEED, client=FakeClient(similar_reply())).results[0]
    raw = similar_reply()["similar_products"][0]
    assert book.description.startswith("There's a reason We Are Legion") and "<" not in book.description
    assert book == Book(
        rank=1, id="B01L082HJ2", asin="B01L082HJ2", title="We Are Legion (We Are Bob)",
        authors=["Dennis E. Taylor"], url="https://www.audible.com/pd/B01L082HJ2", language="en",
        rating=4.670225850240974, ratings_count=109763, series="Bobiverse", series_position=1.0,
        narrators=["Ray Porter"], description=book.description, duration_minutes=raw["runtime_length_min"],
        genres=["Science Fiction & Fantasy", "Science Fiction", "First Contact", "Hard Science Fiction"],
        cover_url="https://m.media-amazon.com/images/I/51yMirAE25L._SL500_.jpg", raw=raw)
    assert isinstance(book.series_position, float)


def test_sparse_product():
    product = {"asin": "B000TEST03", "title": "A Sparse Book"}
    book = audible.similar_to(SEED, client=FakeClient({"similar_products": [product]})).results[0]
    assert book == Book(rank=1, id="B000TEST03", asin="B000TEST03", title="A Sparse Book", authors=[],
                        url="https://www.audible.com/pd/B000TEST03", raw=product)


def test_a_contributor_with_another_role_is_filtered_but_kept_in_raw():
    book = audible.similar_to(SEED, client=FakeClient(similar_reply())).results[1]
    assert book.authors == ["Bram Stoker"]
    assert "Robyn Ahern - adaptation" in [a["name"] for a in book.raw["authors"]]


@pytest.mark.parametrize("role", [
    "translator", "Translator", "illustrator", "editor", "editor/translator", "contributor", "foreword",
    "foreword by", "introduction", "adapted by", "adaptation", "afterword", "preface"])
def test_other_contributor_roles_are_filtered(role):
    assert only_book(authors=[{"name": "A Writer"}, {"name": f"Pat Other - {role}"}]).authors == ["A Writer"]


@pytest.mark.parametrize("name", ["Ann Editor", "Jean-Paul Sartre", "Translator Smith"])
def test_a_name_is_not_filtered_for_looking_like_a_role(name):
    assert only_book(authors=[{"name": name}]).authors == [name]


def test_an_unknown_suffix_is_kept_and_mentioned(capsys):
    assert only_book(authors=[{"name": "Pat Other - Übersetzer"}]).authors == ["Pat Other - Übersetzer"]
    assert "Pat Other - Übersetzer" in capsys.readouterr().err


def test_a_contributor_without_a_name_is_mentioned(capsys):
    book = only_book(authors=[{"asin": "NONAME1"}, {"name": "A Writer"}])
    assert book.authors == ["A Writer"] and "NONAME1" in capsys.readouterr().err


def test_present_but_empty_lists_stay_empty():
    book = only_book(narrators=[], category_ladders=[], series=[], publisher_summary="")
    assert (book.narrators, book.genres, book.series, book.description) == ([], [], None, None)


@pytest.mark.parametrize("sequence, position", [("2.5", 2.5), ("1-3", None), ("nan", None), (None, None)])
def test_series_position(sequence, position, capsys):
    book = only_book(series=[{"title": "S", "sequence": sequence}])
    assert (book.series, book.series_position) == ("S", position)
    if sequence and position is None:
        assert sequence in capsys.readouterr().err


def test_a_rating_that_is_not_a_number_is_null_and_mentioned(capsys):
    book = only_book(rating={"overall_distribution": {"average_rating": "lots", "num_ratings": "12"}})
    assert (book.rating, book.ratings_count) == (None, 12)
    assert "lots" in capsys.readouterr().err


def test_a_long_summary_is_not_shortened():
    text = "word " * 5000 + "1 < 2 and <3"
    assert only_book(publisher_summary=f"<p>{text}</p>").description == text


@pytest.mark.parametrize("summary", ["Kept <i", "Kept <!-- never closed. More.", 'Kept <a href="x'])
def test_unfinished_markup_in_a_summary_is_kept_and_mentioned(summary, capsys):
    assert only_book(publisher_summary=summary).description == summary
    assert "unfinished" in capsys.readouterr().err


def test_a_summary_ending_in_an_entity_without_semicolon_is_complete():
    assert only_book(publisher_summary="AT&T &amp").description == "AT&T &"


@pytest.mark.parametrize("cap, sent", [(None, 50), (80, 50), (50, 50), (10, 10)])
def test_request_count(config, cap, sent):
    config["max_similar"] = cap
    client = FakeClient(similar_reply())
    audible.similar_to(SEED, client=client)
    assert client.calls[0][1]["num_results"] == sent


@pytest.mark.parametrize("cap, count, kept, limited", [
    (2, 2, 2, True), (2, 3, 2, True), (50, 2, 2, False), (50, 50, 50, False), (None, 50, 50, False),
    (80, 50, 50, False), (10, 9, 9, False)])
def test_cap_reported(config, capsys, cap, count, kept, limited):
    config["max_similar"] = cap
    result = audible.similar_to(SEED, client=FakeClient(products(count)))
    assert len(result.results) == kept and result.limited_by_config is limited
    assert result.error is None and result.available is None
    assert (f"max_similar={cap} in config.yaml" in capsys.readouterr().err) is limited


@pytest.mark.parametrize("cap", [None, 80])
def test_the_sites_maximum_is_mentioned_when_reached(config, capsys, cap):
    config["max_similar"] = cap
    audible.similar_to(SEED, client=FakeClient(products(50)))
    assert "at most 50" in capsys.readouterr().err


def test_empty_similar():
    result = audible.similar_to(SEED, client=FakeClient({"similar_products": []}))
    assert result.results == [] and result.error is None


def test_other_keys_in_the_reply_are_shown_not_guessed_at(capsys):
    result = audible.similar_to(SEED, client=FakeClient({**products(1), "total_results": 321,
                                                         "response_groups": ["media"]}))
    assert result.available is None
    err = capsys.readouterr().err
    assert "total_results" in err and "321" in err


def test_direct_similar_to_matches_by_id_alone():
    result = audible.similar_to(SEED, client=FakeClient(products(0)))
    assert result.to_dict()["seed"] == {"asked": None, "matched": {"id": SEED, "title": None, "authors": []}}


def test_similar_to_keeps_a_given_match():
    matched = Book(rank=3, id=SEED, title="Project Hail Mary", authors=["Andy Weir"])
    assert audible.similar_to(SEED, matched, client=FakeClient(products(0))).matched == matched


@pytest.mark.parametrize("bad", [{"title": "No asin"}, {"asin": "NOTITLE"}, "junk",
                                 {"asin": "BADSHAPE", "title": "T", "authors": "a string"}])
def test_a_product_that_cannot_be_mapped_is_reported_not_dropped_silently(bad):
    reply = products(2)
    reply["similar_products"].insert(1, bad)
    result = audible.similar_to(SEED, client=FakeClient(reply))
    assert [(b.rank, b.id) for b in result.results] == [(1, "A1"), (2, "A2")]
    assert "incomplete" in result.error and json.dumps(bad) in result.error


@pytest.mark.parametrize("body", [{}, {"similar_products": None}, {"products": []}, [], None])
def test_unexpected_reply_is_an_error_that_shows_it(body, capsys):
    result = audible.similar_to(SEED, client=FakeClient(body))
    assert result.results == [] and "unexpected response" in result.error and saved_json(result.error) == body
    assert result.error in capsys.readouterr().err


@pytest.mark.parametrize("body", [{}, {"products": None}, [], None])
def test_unexpected_search_reply(body, capsys):
    result = audible.search("x", client=FakeClient(body))
    assert result.results == [] and "unexpected response" in result.error and saved_json(result.error) == body
    assert result.error in capsys.readouterr().err


@pytest.mark.parametrize("call", [
    lambda client: audible.search("x", client=client), lambda client: audible.similar_to("1", client=client),
    lambda client: audible.similar("x", client=client)])
def test_request_failure_fills_the_error_and_logs_it(call, capsys):
    result = call(FakeClient(SourceError("audible HTTP 503: down for a while")))
    assert result.error == "audible HTTP 503: down for a while" and result.results == []
    assert "audible HTTP 503: down for a while" in capsys.readouterr().err


def test_similar_uses_the_first_result_by_the_author():
    reply = search_reply()
    reply["products"].reverse()
    client = FakeClient(reply, similar_reply())
    result = audible.similar("Project Hail Mary", "Andy Weir", client=client)
    assert result.error is None and len(result.results) == 3
    assert result.asked == {"title": "Project Hail Mary", "author": "Andy Weir"}
    assert result.matched.id == SEED and client.calls[1][0].endswith(f"/{SEED}/sims")


def test_similar_wrong_author(capsys):
    client = FakeClient(search_reply())
    result = audible.similar("Project Hail Mary", "Frank Herbert", client=client)
    assert "Frank Herbert" in result.error and result.matched is None and result.results == []
    assert len(client.calls) == 1 and result.error in capsys.readouterr().err


def test_similar_with_nothing_found():
    result = audible.similar("qqq", client=FakeClient({"products": []}))
    assert "no search results" in result.error and result.matched is None


def test_similar_carries_a_search_error_along():
    reply = search_reply()
    reply["products"].append({"asin": "NOTITLE"})
    result = audible.similar("Project Hail Mary", client=FakeClient(reply, similar_reply()))
    assert len(result.results) == 3 and result.error.startswith("search: ") and "NOTITLE" in result.error


@pytest.mark.parametrize("call", [
    lambda: audible.search("x"), lambda: audible.similar_to("1"), lambda: audible.similar("x", "y")])
@pytest.mark.parametrize("broken", ["config", "section", "client"])
def test_setup_failures_fill_the_error(monkeypatch, capsys, call, broken):
    def fail(*args, **kwargs):
        raise OSError("cannot set up")

    if broken == "config":
        monkeypatch.setattr(audible, "load_config", fail)
    elif broken == "section":
        monkeypatch.setattr(audible, "load_config", lambda: {"timeout_seconds": 7})
    else:
        monkeypatch.setattr(audible, "Client", fail)
    result = call()
    assert result.source == "audible" and result.results == []
    assert ("audible" if broken == "section" else "cannot set up") in result.error
    assert result.error in capsys.readouterr().err
    result.to_dict()


def test_client_is_built_from_the_config(monkeypatch, config):
    built = []

    def make(name, settings, timeout):
        built.append((name, settings, timeout))
        return FakeClient(search_reply(), similar_reply())

    monkeypatch.setattr(audible, "Client", make)
    assert audible.similar("Project Hail Mary").error is None
    assert built == [("audible", config, 7)]
