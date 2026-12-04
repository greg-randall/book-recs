"""Offline tests. The fixtures are saved real responses."""

import copy
import json
from pathlib import Path

import pytest

from book import Book
from sources import goodreads
from sources.common import SourceError
from tests.helpers import saved_json

FIXTURES = Path(__file__).parent / "fixtures"
PHM_ID = "kca://book/amzn1.gr.book.v3.7WmufEffpivF1XTp"
FIRST_SIMILAR_ID = "kca://book/amzn1.gr.book.v3.DEkFEMTVAOxkOWnD"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def search_page():
    return fixture("goodreads_search.json")


def similar_page(more=True, token=None):
    body = fixture("goodreads_similar.json")
    info = body["data"]["getSimilarBooks"]["pageInfo"]
    info["hasNextPage"] = more
    if token is not None:
        info["nextPageToken"] = token
    return body


class FakeClient:
    """Hands out the given replies in order. An exception among them is raised."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def post_json(self, url, body, headers=None):
        self.calls.append((url, copy.deepcopy(body), headers))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def config(monkeypatch):
    settings = {"url": "https://example.test/graphql", "api_key": "test-key", "page_size": 20,
                "impersonate": "chrome", "max_similar": None, "delay_seconds": 0}
    whole = {"goodreads": settings, "timeout_seconds": 7}
    monkeypatch.setattr(goodreads, "load_config", lambda: whole)
    monkeypatch.setattr(goodreads, "_look_up", lambda *a: None)  # tested on its own below
    return settings


REAL_LOOK_UP = goodreads._look_up


def test_a_run_by_id_names_the_book(monkeypatch):
    monkeypatch.setattr(goodreads, "_look_up", REAL_LOOK_UP)
    named = {"data": {"getBook": {"id": PHM_ID, "title": "Named", "details": {"language": {"name": "en"}}}}}
    result = goodreads.similar_to(PHM_ID, client=FakeClient(similar_page(more=False), named))
    assert (result.matched.title, result.matched.language) == ("Named", "en")
    result = goodreads.similar_to(PHM_ID, client=FakeClient(similar_page(more=False), {"errors": ["no"]}))
    assert result.error is None and result.matched.title is None and len(result.results) == 20


def test_name():
    assert goodreads.NAME == "goodreads"


def test_search_maps_candidates():
    client = FakeClient(search_page())
    result = goodreads.search("Project Hail Mary", "Andy Weir", client=client)
    assert result.source == "goodreads" and result.error is None
    assert [b.rank for b in result.results] == [1, 2, 3, 4, 5]
    first = result.results[0]
    assert (first.id, first.title, first.authors) == (PHM_ID, "Project Hail Mary", ["Andy Weir"])
    assert first.raw == search_page()["data"]["getSearchSuggestions"]["edges"][0]["node"]
    assert (first.url, first.language, first.rating, first.ratings_count) == (None, None, None, None)
    url, body, headers = client.calls[0]
    assert url == "https://example.test/graphql" and headers == {"X-Api-Key": "test-key"}
    assert body["variables"] == {"q": "Project Hail Mary Andy Weir"}
    assert "getSearchSuggestions" in body["query"]


def test_search_without_author_sends_the_title_alone():
    client = FakeClient(search_page())
    goodreads.search("Dune", client=client)
    assert client.calls[0][1]["variables"] == {"q": "Dune"}


def test_search_leaves_out_suggestions_that_are_not_books_and_says_so(capsys):
    body = search_page()
    body["data"]["getSearchSuggestions"]["edges"].insert(0, {})
    result = goodreads.search("x", client=FakeClient(body))
    assert result.error is None and [b.rank for b in result.results] == [1, 2, 3, 4, 5]
    assert "1 suggestion" in capsys.readouterr().err


def test_similar_to_pages(capsys):
    client = FakeClient(similar_page(), similar_page(more=False))
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 40 and result.available == 101
    assert [b.rank for b in result.results] == list(range(1, 41))
    assert result.error is None and result.limited_by_config is False
    first = result.results[0]
    assert (first.id, first.title, first.authors) == (FIRST_SIMILAR_ID, "Dungeon Crawler Carl", ["Matt Dinniman"])
    assert (first.rating, first.ratings_count, first.language) == (4.33, 297393, "en")
    assert first.url == "https://www.goodreads.com/book/show/211721806-dungeon-crawler-carl"
    assert first.raw == similar_page()["data"]["getSimilarBooks"]["edges"][0]["node"]
    assert first.series is None and first.isbns is None and first.description is None
    variables = [body["variables"] for _, body, _ in client.calls]
    assert variables == [{"id": PHM_ID, "limit": 20, "after": None},
                         {"id": PHM_ID, "limit": 20, "after": "eyJuZXh0X3BhZ2UiOjJ9"}]
    assert "id legacyId" in client.calls[0][1]["query"]
    assert all(headers == {"X-Api-Key": "test-key"} for _, _, headers in client.calls)
    captured = capsys.readouterr()
    assert captured.out == "" and "page 1" in captured.err and "page 2" in captured.err
    assert "40" in captured.err and "101" in captured.err


def test_direct_similar_to_matches_by_id_alone():
    result = goodreads.similar_to(PHM_ID, client=FakeClient(similar_page(more=False)))
    assert result.to_dict()["seed"] == {"asked": None, "matched": {"id": PHM_ID, "title": None, "authors": []}}


def test_similar_to_keeps_a_given_match():
    matched = Book(rank=3, id=PHM_ID, title="Project Hail Mary", authors=["Andy Weir"])
    result = goodreads.similar_to(PHM_ID, matched, client=FakeClient(similar_page(more=False)))
    assert result.matched == matched


def test_names_have_runs_of_spaces_collapsed_but_raw_is_untouched():
    result = goodreads.similar_to(PHM_ID, client=FakeClient(similar_page(more=False)))
    book = next(b for b in result.results if b.title == "The Correspondent")
    assert book.authors == ["Virginia Evans"]
    assert book.raw["primaryContributorEdge"]["node"]["name"] == "Virginia      Evans"


def test_missing_optional_keys_are_null():
    body = similar_page(more=False)
    body["data"]["getSimilarBooks"]["edges"] = [{"node": {"id": "a", "title": "T", "details": {"language": None},
                                                          "primaryContributorEdge": None}}]
    del body["data"]["getSimilarBooks"]["totalCount"]
    result = goodreads.similar_to(PHM_ID, client=FakeClient(body))
    assert result.error is None and result.available is None
    assert result.results == [Book(rank=1, id="a", title="T", authors=[], raw=result.results[0].raw)]


@pytest.mark.parametrize("missing", ["id", "title"])
def test_an_entry_without_id_or_title_is_reported_not_silently_dropped(missing):
    body = similar_page(more=False)
    del body["data"]["getSimilarBooks"]["edges"][1]["node"][missing]
    result = goodreads.similar_to(PHM_ID, client=FakeClient(body))
    assert len(result.results) == 19 and [b.rank for b in result.results] == list(range(1, 20))
    assert "incomplete" in result.error and "238226942" in result.error


def test_repeated_token():
    client = FakeClient(similar_page(token="same"), similar_page(token="same"))
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 40 and len(client.calls) == 2
    assert "incomplete" in result.error and "repeated" in result.error


@pytest.mark.parametrize("token", ["", None])
def test_missing_token(token):
    body = similar_page()
    body["data"]["getSimilarBooks"]["pageInfo"]["nextPageToken"] = token
    result = goodreads.similar_to(PHM_ID, client=FakeClient(body))
    assert len(result.results) == 20 and "incomplete" in result.error and "missing" in result.error


def test_second_page_fails():
    client = FakeClient(similar_page(), SourceError("goodreads HTTP 503: down for a while"))
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 20 and result.available == 101
    assert "goodreads HTTP 503: down for a while" in result.error and "incomplete" in result.error


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": {"getSimilarBooks": None}}, [], None])
def test_unexpected_reply_is_an_error_that_shows_it(body):
    result = goodreads.similar_to(PHM_ID, client=FakeClient(similar_page(), body))
    assert len(result.results) == 20
    assert "unexpected response" in result.error and saved_json(result.error) == body
    search = goodreads.search("x", client=FakeClient(body))
    assert search.results == [] and "unexpected response" in search.error


def test_cap(config, capsys):
    config["max_similar"] = 5
    client = FakeClient(similar_page())
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 5 and result.limited_by_config is True and len(client.calls) == 1
    assert result.error is None and result.available == 101
    err = capsys.readouterr().err
    assert "max_similar" in err and "5" in err


@pytest.mark.parametrize("cap, more, limited", [(20, True, True), (20, False, False), (50, False, False)])
def test_cap_is_only_reported_when_it_cuts(config, cap, more, limited):
    config["max_similar"] = cap
    client = FakeClient(similar_page(more=more))
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 20 and result.limited_by_config is limited and len(client.calls) == 1


def test_similar_uses_the_first_result_by_the_author():
    client = FakeClient(search_page(), similar_page(more=False))
    result = goodreads.similar("Project Hail Mary", "Andy Weir", client=client)
    assert result.error is None and len(result.results) == 20
    assert result.asked == {"title": "Project Hail Mary", "author": "Andy Weir"}
    assert result.matched.id == PHM_ID and client.calls[1][1]["variables"]["id"] == PHM_ID


def test_similar_wrong_author(monkeypatch):
    monkeypatch.setattr(goodreads, "similar_to", lambda *a, **k: pytest.fail("similar_to called"))
    result = goodreads.similar("Project Hail Mary", "Frank Herbert", client=FakeClient(search_page()))
    assert "Frank Herbert" in result.error and result.matched is None and result.results == []
    assert result.asked == {"title": "Project Hail Mary", "author": "Frank Herbert"}


def test_similar_with_nothing_found():
    body = {"data": {"getSearchSuggestions": {"edges": []}}}
    result = goodreads.similar("qqq", client=FakeClient(body))
    assert "no search results" in result.error and result.matched is None


def test_similar_when_search_fails():
    result = goodreads.similar("x", client=FakeClient(SourceError("goodreads request failed: no route")))
    assert result.error == "goodreads request failed: no route" and result.matched is None


def test_graphql_errors():
    body = {"errors": [{"message": "boom"}, {"message": "bang"}]}
    for result in (goodreads.search("x", client=FakeClient(body)),
                   goodreads.similar_to(PHM_ID, client=FakeClient(body)),
                   goodreads.similar("x", client=FakeClient(body))):
        assert "boom" in result.error and "bang" in result.error and result.results == []


def test_data_sent_alongside_graphql_errors_is_kept():
    body = {**similar_page(), "errors": [{"message": "boom"}]}
    client = FakeClient(body)
    result = goodreads.similar_to(PHM_ID, client=client)
    assert len(result.results) == 20 and len(client.calls) == 1
    assert "boom" in result.error and "incomplete" in result.error
    found = goodreads.search("x", client=FakeClient({**search_page(), "errors": [{"message": "boom"}]}))
    assert len(found.results) == 5 and "boom" in found.error


def test_similar_carries_a_search_error_along():
    first = {**search_page(), "errors": [{"message": "boom"}]}
    result = goodreads.similar("Project Hail Mary", client=FakeClient(first, similar_page(more=False)))
    assert len(result.results) == 20 and "search" in result.error and "boom" in result.error


@pytest.mark.parametrize("call", [
    lambda: goodreads.search("x"), lambda: goodreads.similar_to("1"), lambda: goodreads.similar("x", "y")])
@pytest.mark.parametrize("broken", ["config", "section", "client"])
def test_setup_failures_fill_the_error(monkeypatch, call, broken):
    def fail(*args, **kwargs):
        raise OSError("cannot set up")

    if broken == "config":
        monkeypatch.setattr(goodreads, "load_config", fail)
    elif broken == "section":
        monkeypatch.setattr(goodreads, "load_config", lambda: {"timeout_seconds": 7})
    else:
        monkeypatch.setattr(goodreads, "Client", fail)
    result = call()
    assert result.source == "goodreads" and result.results == []
    assert ("goodreads" if broken == "section" else "cannot set up") in result.error
    result.to_dict()


def test_client_is_built_from_the_config(monkeypatch, config):
    built = []

    def make(name, settings, timeout):
        built.append((name, settings, timeout))
        return FakeClient(search_page(), similar_page(more=False))

    monkeypatch.setattr(goodreads, "Client", make)
    assert goodreads.similar("Project Hail Mary").error is None
    assert built == [("goodreads", config, 7)]


@pytest.mark.parametrize("call", [
    lambda client: goodreads.search("x", client=client), lambda client: goodreads.similar_to("1", client=client),
    lambda client: goodreads.similar("x", client=client)])
def test_request_failure_is_logged(call, capsys):
    result = call(FakeClient(SourceError("goodreads HTTP 503: down for a while")))
    captured = capsys.readouterr()
    assert result.error in captured.err and captured.out == ""


def test_no_seed_is_logged(capsys):
    result = goodreads.similar("Project Hail Mary", "Frank Herbert", client=FakeClient(search_page()))
    assert result.error in capsys.readouterr().err


def test_setup_failure_in_similar_is_logged(monkeypatch, capsys):
    monkeypatch.setattr(goodreads, "load_config", lambda: {"timeout_seconds": 7})
    for call in (goodreads.search, goodreads.similar):
        result = call("x")
        assert result.error in capsys.readouterr().err
