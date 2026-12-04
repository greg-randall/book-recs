"""Offline tests, with fake tokens in temporary .env files. The real .env is never read.

The fixtures are real replies for "Project Hail Mary" (saved 2026-12-03): the search reply keeps two of its hits,
and the books reply keeps only the "Genre" tags. They hold public book data only.
"""

import copy
import json
from pathlib import Path

import pytest

from book import Book
from sources import common, hardcover
from sources.common import Client, SourceError
from tests.helpers import saved_json

FIXTURES = Path(__file__).parent / "fixtures"
SEED = "427578"
TOKEN = "hc_FAKETOKEN123"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def search_reply():
    return fixture("hardcover_search.json")


def seed_reply(ids="keep"):
    body = fixture("hardcover_seed.json")
    if ids != "keep":
        body["data"]["books"][0]["cached_similar_book_ids"] = ids
    return body


def similar_ids():
    return seed_reply()["data"]["books"][0]["cached_similar_book_ids"]


def books_reply():
    """The saved books, in an order unlike the seed's list."""
    body = fixture("hardcover_books.json")
    body["data"]["books"].sort(key=lambda b: b["id"])
    return body


def books(*entries):
    return {"data": {"books": list(entries)}}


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
    settings = {"url": "https://example.test/graphql", "token_variable": "HARDCOVER_API_KEY", "search_results": 10,
                "impersonate": None, "user_agent": "test", "max_similar": None, "delay_seconds": 0}
    whole = {"hardcover": settings, "timeout_seconds": 7}
    monkeypatch.setattr(hardcover, "load_config", lambda: whole)
    return settings


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    path = tmp_path / ".env"
    path.write_text(f"HARDCOVER_API_KEY={TOKEN}\n", encoding="utf-8")
    monkeypatch.setattr(hardcover, "ENV_PATH", path)
    return path


CALLS = [lambda client: hardcover.search("x", client=client), lambda client: hardcover.similar_to(SEED, client=client),
         lambda client: hardcover.similar("x", client=client)]


def test_name_and_env_path(monkeypatch):
    assert hardcover.NAME == "hardcover"
    monkeypatch.undo()
    assert hardcover.ENV_PATH == Path(__file__).resolve().parent.parent / ".env"


@pytest.mark.parametrize("line", [
    'HARDCOVER_API_KEY="Bearer hc_x"', "HARDCOVER_API_KEY=hc_x", "HARDCOVER_API_KEY='  bearer   hc_x  '",
    "﻿HARDCOVER_API_KEY=Bearer hc_x", "OTHER=1\nexport HARDCOVER_API_KEY=hc_x"])
def test_token_cleaning(tmp_path, line):
    path = tmp_path / "token.env"
    path.write_text(line + "\n", encoding="utf-8")
    assert hardcover.read_token("hardcover", path, "HARDCOVER_API_KEY") == "hc_x"


@pytest.mark.parametrize("content", [
    None, "", "HARDCOVER_API_KEY=", 'HARDCOVER_API_KEY="   "', "HARDCOVER_API_KEY=Bearer ", "HARDCOVER_API_KEY",
    "OTHER=hc_x"])
@pytest.mark.parametrize("call", CALLS)
def test_missing_token(env, content, call, capsys):
    if content is None:
        env.unlink()
    else:
        env.write_text(content + "\n", encoding="utf-8")
    client = FakeClient()
    result = call(client)
    assert ".env" in result.error and "HARDCOVER_API_KEY" in result.error
    assert result.results == [] and client.calls == []
    captured = capsys.readouterr()
    assert result.error in captured.err and captured.out == ""


def test_the_configured_variable_is_read(config, env):
    config["token_variable"] = "OTHER_NAME"
    env.write_text("OTHER_NAME=hc_other\n", encoding="utf-8")
    client = FakeClient(search_reply())
    assert hardcover.search("x", client=client).error is None
    assert client.calls[0][2] == {"authorization": "Bearer hc_other"}


def test_search_request(capsys):
    client = FakeClient(search_reply())
    result = hardcover.search("Project Hail Mary", "Andy Weir", client=client)
    assert result.source == "hardcover" and result.error is None
    url, body, headers = client.calls[0]
    assert url == "https://example.test/graphql" and headers == {"authorization": f"Bearer {TOKEN}"}
    assert body["variables"] == {"q": "Project Hail Mary Andy Weir", "n": 10}
    assert 'query_type: "Book"' in body["query"] and "per_page: $n" in body["query"]
    captured = capsys.readouterr()
    assert captured.out == "" and "searching" in captured.err


def test_search_keeps_the_sites_order():
    found = ordered("Dune", ("Other", 800), ("Dune", None), ("Dune", 900))
    assert found == [("Other", 800), ("Dune", None), ("Dune", 900)]


def test_search_order():
    result = hardcover.search("Project Hail Mary", client=FakeClient(search_reply()))
    assert [(b.rank, b.id, b.readers_count) for b in result.results] == [(1, "510290", 1), (2, "427578", 20377)]
    assert all(isinstance(b.id, str) for b in result.results)


def test_search_document_maps():
    result = hardcover.search("x", client=FakeClient(search_reply()))
    raw = search_reply()["data"]["search"]["results"]["hits"][1]["document"]
    book = result.results[1]
    assert (len(book.isbns), book.description[:11]) == (len(raw["isbns"]), "Ryland Grac")
    assert book == Book(
        rank=2, id=SEED, title="Project Hail Mary", authors=["Andy Weir"],
        url="https://hardcover.app/books/project-hail-mary", rating=4.510688216892596, ratings_count=9590,
        readers_count=20377, isbns=raw["isbns"], description=raw["description"],
        genres=["Science Fiction", "Space", "Adventure", "Hard Science Fiction", "Sci-fi"],
        alternative_titles=raw["alternative_titles"], year=2021, cover_url=raw["image"]["url"], raw=raw)


def test_a_search_documents_series_is_read():
    document = {"id": "1", "title": "T", "featured_series": {"position": 2, "series": {"name": "S"}}}
    book = hardcover.search("x", client=FakeClient(hits(document))).results[0]
    assert (book.series, book.series_position) == ("S", 2.0) and isinstance(book.series_position, float)


def hits(*documents):
    return {"data": {"search": {"results": {"hits": [{"document": d} for d in documents]}}}}


def test_a_sparse_search_document_is_null_not_guessed():
    result = hardcover.search("x", client=FakeClient(hits({"id": "5", "title": " A   Book "})))
    assert result.results == [Book(rank=1, id="5", title="A Book", authors=[], raw={"id": "5", "title": " A   Book "})]


@pytest.mark.parametrize("bad", [
    {"title": "No id"}, {"id": "9"}, {"id": "9", "title": "   "}, {"id": "9", "title": "T", "author_names": "Andy"},
    "junk", None])
def test_a_hit_that_cannot_be_mapped_is_reported(bad):
    result = hardcover.search("x", client=FakeClient(hits({"id": "1", "title": "T"}, bad)))
    assert [(b.rank, b.id) for b in result.results] == [(1, "1")]
    assert "incomplete" in result.error and json.dumps(bad) in result.error


def test_a_series_position_that_is_not_a_number_is_null_and_mentioned(capsys):
    document = {"id": "1", "title": "T", "featured_series": {"position": "first", "series": {"name": "S"}}}
    book = hardcover.search("x", client=FakeClient(hits(document))).results[0]
    assert (book.series, book.series_position) == ("S", None) and "first" in capsys.readouterr().err


def test_other_keys_in_the_search_reply_are_shown(capsys):
    body = search_reply()
    body["data"]["search"]["results"]["found"] = 4321
    body["data"]["search"]["results"]["hits"][0]["text_match"] = 987654
    hardcover.search("x", client=FakeClient(body))
    err = capsys.readouterr().err
    assert "4321" in err and "987654" in err


def test_a_full_search_page_is_reported_as_the_configured_limit(config, capsys):
    config["search_results"] = 2
    hardcover.search("x", client=FakeClient(search_reply()))
    assert "search_results=2" in capsys.readouterr().err


@pytest.mark.parametrize("body", [
    {}, [], None, {"data": None}, {"data": {"search": None}}, {"data": {"search": {"results": None}}},
    {"data": {"search": {"results": {}}}}])
def test_unexpected_search_reply(body, capsys):
    result = hardcover.search("x", client=FakeClient(body))
    assert result.results == [] and "unexpected response" in result.error and saved_json(result.error) == body
    assert result.error in capsys.readouterr().err


def test_similar_requests(capsys):
    client = FakeClient(seed_reply(), books_reply())
    result = hardcover.similar_to(SEED, client=client)
    assert result.error is None
    (_, seed, seed_headers), (_, wanted, headers) = client.calls
    assert seed["variables"] == {"id": 427578} and "cached_similar_book_ids" in seed["query"]
    assert wanted["variables"] == {"ids": similar_ids()}
    assert "ratings_count" in wanted["query"] and "slug" in wanted["query"]
    assert seed_headers == headers == {"authorization": f"Bearer {TOKEN}"}
    captured = capsys.readouterr()
    assert captured.out == "" and "fetching" in captured.err and "100" in captured.err


def test_similar_order():
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply(), books_reply()))
    assert [b.id for b in result.results] == [str(i) for i in similar_ids()]
    assert [b.rank for b in result.results] == list(range(1, 101))
    assert len(result.results) == 100 and result.available == 100 and result.limited_by_config is False
    assert (result.results[0].title, result.results[0].rank) == ("Red Rising", 1)


def test_book_maps():
    book = hardcover.similar_to(SEED, client=FakeClient(seed_reply(), books_reply())).results[0]
    raw = next(b for b in books_reply()["data"]["books"] if b["id"] == similar_ids()[0])
    assert book == Book(
        rank=1, id=str(raw["id"]), title="Red Rising", authors=["Pierce Brown"],
        url="https://hardcover.app/books/red-rising", rating=raw["rating"], ratings_count=4847,
        readers_count=raw["users_count"], series="Red Rising Saga", series_position=1.0,
        description=raw["description"], genres=[t["tag"] for t in raw["cached_tags"]["Genre"]], year=2014,
        cover_url=raw["cached_image"]["url"], raw=raw)


def contributor(name, contribution):
    return {"author": {"name": name}, "contribution": contribution}


def test_only_authors_are_listed_and_url_comes_from_the_slug():
    entry = {"id": 1, "title": "T", "slug": "t-slug", "ratings_count": 3, "cached_contributors": [
        contributor("A  Writer", "Author"), contributor("T Person", "Translator"), contributor("B Writer", None),
        contributor("I Person", "Illustrator")]}
    book = hardcover.similar_to(SEED, client=FakeClient(seed_reply([1]), books(entry))).results[0]
    assert book.authors == ["A Writer", "B Writer"] and book.ratings_count == 3
    assert book.url == "https://hardcover.app/books/t-slug" and book.raw == entry


def test_a_search_documents_illustrator_is_not_an_author():
    document = {"id": "1", "title": "T", "author_names": ["A Writer", "I Person"], "contributions": [
        contributor("A Writer", "Author"), contributor("I Person", "Illustrator")]}
    assert hardcover.search("x", client=FakeClient(hits(document))).results[0].authors == ["A Writer"]


def test_an_author_without_a_name_is_mentioned(capsys):
    entry = {"id": 1, "title": "T", "cached_contributors": [{"author": {"id": 55501}, "contribution": None}]}
    book = hardcover.similar_to(SEED, client=FakeClient(seed_reply([1]), books(entry))).results[0]
    assert book.authors == [] and "55501" in capsys.readouterr().err


def test_seed_fills_matched():
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply([])))
    assert result.to_dict()["seed"] == {
        "asked": None, "matched": {"id": SEED, "title": "Project Hail Mary", "authors": ["Andy Weir"]}}


def test_similar_to_keeps_a_given_match():
    matched = Book(rank=3, id=SEED, title="Given", authors=["Andy Weir"])
    assert hardcover.similar_to(SEED, matched, client=FakeClient(seed_reply([]))).matched == matched


def test_unknown_id(capsys):
    result = hardcover.similar_to("999", client=FakeClient(books()))
    assert result.matched is None and result.results == [] and "999" in result.error
    assert "incomplete" not in result.error and result.error in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["abc", "", "1.5", None])
def test_an_id_that_is_not_a_number_sends_no_request(bad):
    client = FakeClient()
    result = hardcover.similar_to(bad, client=client)
    assert "hardcover" in result.error and repr(bad) in result.error and client.calls == []


def test_a_seed_with_a_blank_title_is_not_given_an_empty_title():
    body = seed_reply([])
    body["data"]["books"][0]["title"] = "  "
    result = hardcover.similar_to(SEED, client=FakeClient(body))
    assert result.matched.title is None and "title" in result.error


def test_missing_ids(capsys):
    gone = [similar_ids()[0], similar_ids()[41]]
    body = books_reply()
    body["data"]["books"] = [b for b in body["data"]["books"] if b["id"] not in gone]
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply(), body))
    assert len(result.results) == 98 and result.available == 100
    assert [b.rank for b in result.results] == list(range(1, 99))
    assert all(str(i) in result.error for i in gone) and "incomplete" in result.error
    assert result.error in capsys.readouterr().err


@pytest.mark.parametrize("ids", [[], None])
def test_no_similar_list(ids):
    client = FakeClient(seed_reply(ids))
    result = hardcover.similar_to(SEED, client=client)
    assert result.results == [] and result.error is None and result.available == 0 and len(client.calls) == 1


@pytest.mark.parametrize("ids", ["absent", "text"])
def test_an_unusable_similar_list_is_an_error(ids):
    body = seed_reply("427473")
    if ids == "absent":
        del body["data"]["books"][0]["cached_similar_book_ids"]
    result = hardcover.similar_to(SEED, client=FakeClient(body))
    assert result.results == [] and result.available is None and "cached_similar_book_ids" in result.error


def test_an_entry_in_the_similar_list_that_is_not_an_id_is_reported():
    client = FakeClient(seed_reply([1, None, "x7"]), books({"id": 1, "title": "T"}))
    result = hardcover.similar_to(SEED, client=client)
    assert client.calls[1][1]["variables"] == {"ids": [1]} and result.available == 3
    assert [b.id for b in result.results] == ["1"] and "null" in result.error and "x7" in result.error


@pytest.mark.parametrize("bad", [{"id": 2}, {"id": 2, "title": " "}, {"title": "No id"}, "junk",
                                 {"id": 2, "title": "T", "cached_contributors": "text"}])
def test_a_book_that_cannot_be_mapped_is_reported(bad):
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply([1, 2]), books({"id": 1, "title": "T"}, bad)))
    assert [b.id for b in result.results] == ["1"]
    assert json.dumps(bad) in result.error and "incomplete" in result.error


@pytest.mark.parametrize("extra", [{"id": 77, "title": "Not asked for"}, {"id": 1, "title": "Sent twice"}])
def test_a_book_that_has_no_place_in_the_list_is_reported(extra):
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply([1]), books({"id": 1, "title": "T"}, extra)))
    assert [b.title for b in result.results] == ["T"] and extra["title"] in result.error


def test_cap(config, capsys):
    config["max_similar"] = 10
    client = FakeClient(seed_reply(), books_reply())
    first_ten = similar_ids()[:10]
    client.replies[1]["data"]["books"] = [b for b in client.replies[1]["data"]["books"] if b["id"] in first_ten]
    result = hardcover.similar_to(SEED, client=client)
    assert len(result.results) == 10 and result.available == 100 and result.limited_by_config is True
    assert result.error is None and client.calls[1][1]["variables"] == {"ids": first_ten}
    assert "max_similar=10 in config.yaml" in capsys.readouterr().err


@pytest.mark.parametrize("cap", [100, 200])
def test_a_cap_that_cuts_nothing_is_not_reported(config, cap):
    config["max_similar"] = cap
    result = hardcover.similar_to(SEED, client=FakeClient(seed_reply(), books_reply()))
    assert len(result.results) == 100 and result.limited_by_config is False


def test_books_request_fails():
    client = FakeClient(seed_reply(), SourceError("hardcover HTTP 503: down"))
    result = hardcover.similar_to(SEED, client=client)
    assert result.available == 100 and "HTTP 503: down" in result.error and "incomplete" in result.error
    assert result.matched.title == "Project Hail Mary"


@pytest.mark.parametrize("body", [{}, [], None, {"data": None}, {"data": {"books": None}}])
def test_unexpected_reply_is_an_error_that_shows_it(body):
    for replies in ([body], [seed_reply(), body]):
        result = hardcover.similar_to(SEED, client=FakeClient(*replies))
        assert result.results == [] and "unexpected response" in result.error and saved_json(result.error) == body


def test_graphql_errors():
    body = {"errors": [{"message": "boom"}, {"message": "bang"}]}
    for call in CALLS:
        result = call(FakeClient(body))
        assert "boom" in result.error and "bang" in result.error and result.results == []


def test_data_sent_alongside_graphql_errors_is_kept():
    extra = {"errors": [{"message": "boom"}]}
    result = hardcover.similar_to(SEED, client=FakeClient({**seed_reply(), **extra}, {**books_reply(), **extra}))
    assert len(result.results) == 100 and "boom" in result.error and "incomplete" in result.error
    found = hardcover.search("x", client=FakeClient({**search_reply(), **extra}))
    assert len(found.results) == 2 and "boom" in found.error


def test_similar_uses_the_most_read_result_by_the_author():
    client = FakeClient(search_reply(), seed_reply(), books_reply())
    result = hardcover.similar("Project Hail Mary", "Andy Weir", client=client)
    assert result.error is None and len(result.results) == 100
    assert result.asked == {"title": "Project Hail Mary", "author": "Andy Weir"}
    assert result.matched.id == SEED and client.calls[1][1]["variables"] == {"id": 427578}


def test_similar_wrong_author(capsys):
    client = FakeClient(search_reply())
    result = hardcover.similar("Project Hail Mary", "Frank Herbert", client=client)
    assert "Frank Herbert" in result.error and result.matched is None and len(client.calls) == 1
    assert result.error in capsys.readouterr().err


@pytest.mark.parametrize("call", CALLS)
def test_request_failure_fills_the_error_and_logs_it(call, capsys):
    result = call(FakeClient(SourceError("hardcover HTTP 503: down for a while")))
    assert result.error == "hardcover HTTP 503: down for a while" and result.results == []
    assert result.error in capsys.readouterr().err


@pytest.mark.parametrize("call", [
    lambda: hardcover.search("x"), lambda: hardcover.similar_to("1"), lambda: hardcover.similar("x", "y")])
@pytest.mark.parametrize("broken", ["config", "section", "client", "env"])
def test_setup_failures_fill_the_error(monkeypatch, capsys, env, call, broken):
    def fail(*args, **kwargs):
        raise OSError("cannot set up")

    monkeypatch.setattr(hardcover, "Client", lambda *a: FakeClient())
    if broken == "config":
        monkeypatch.setattr(hardcover, "load_config", fail)
    elif broken == "section":
        monkeypatch.setattr(hardcover, "load_config", lambda: {"timeout_seconds": 7})
    elif broken == "client":
        monkeypatch.setattr(hardcover, "Client", fail)
    else:
        monkeypatch.setattr(common, "dotenv_values", fail)
    result = call()
    assert result.source == "hardcover" and result.results == []
    assert ("hardcover" if broken == "section" else "cannot set up") in result.error
    assert result.error in capsys.readouterr().err
    result.to_dict()


def test_client_is_built_from_the_config(monkeypatch, config):
    built = []

    def make(name, settings, timeout):
        built.append((name, settings, timeout))
        return FakeClient(search_reply(), seed_reply([]))

    monkeypatch.setattr(hardcover, "Client", make)
    assert hardcover.similar("Project Hail Mary").error is None
    assert built == [("hardcover", config, 7)]


class RejectingSession:
    """Answers every request with HTTP 401, quoting the credentials back."""

    headers = {}

    def request(self, method, url, headers=None, **kwargs):
        class Response:
            status_code = 401
            text = f"bad token: {headers['authorization']} / {TOKEN}"

        return Response()


@pytest.mark.parametrize("call", CALLS)
def test_token_never_in_output(call, capsys):
    result = call(Client("hardcover", {"delay_seconds": 0}, session=RejectingSession()))
    assert "401" in result.error and ".env" in result.error
    captured = capsys.readouterr()
    assert TOKEN not in json.dumps(result.to_dict()) + captured.out + captured.err


def echoing(body):
    """The reply with the token put in places a site could echo it."""
    body["errors"] = [{"message": f"saw Bearer {TOKEN}"}]
    body["note"] = {TOKEN: [TOKEN]}
    return body


def test_a_token_echoed_in_an_accepted_reply_is_removed(capsys):
    found = search_reply()
    found["data"]["search"]["results"]["hits"][0]["document"]["description"] = f"echo {TOKEN}"
    found["data"]["search"]["results"]["echo"] = TOKEN
    wanted = books({"id": 1, "title": f"T {TOKEN}", "extra": {TOKEN: [f"Bearer {TOKEN}"]}}, {"junk": TOKEN})
    results = [hardcover.search("x", client=FakeClient(echoing(found))),
               hardcover.similar_to(SEED, client=FakeClient(echoing(seed_reply([1])), echoing(wanted))),
               hardcover.search("x", client=FakeClient({"unexpected": TOKEN})),
               hardcover.search("x", client=FakeClient(RuntimeError(f"library quoted {TOKEN}")))]
    captured = capsys.readouterr()
    everything = "".join(json.dumps(r.to_dict()) for r in results) + captured.out + captured.err
    assert TOKEN not in everything and "<header value removed>" in everything


def found_hits(*titles_and_readers):
    """Search hits by one author, with ids 1, 2, ... A reader count of None leaves users_count out."""
    documents = []
    for number, (title, readers) in enumerate(titles_and_readers, 1):
        document = {"id": str(number), "title": title, "author_names": ["Frank Herbert"]}
        if readers is not None:
            document["users_count"] = readers
        documents.append(document)
    return hits(*documents)


def ordered(asked, *titles_and_readers):
    result = hardcover.search(asked, client=FakeClient(found_hits(*titles_and_readers)))
    assert result.error is None
    assert [b.rank for b in result.results] == list(range(1, len(titles_and_readers) + 1))
    return [(b.title, b.readers_count) for b in result.results]


def test_the_asked_title_is_the_seed_even_when_another_book_is_more_read():
    client = FakeClient(found_hits(("Dune Messiah", 5), ("Dune", 50)), seed_reply([]))
    client.replies[1]["data"]["books"][0]["id"] = 1
    result = hardcover.similar("Dune Messiah", "Frank Herbert", client=client)
    assert result.error is None and (result.matched.id, result.matched.title) == ("1", "Dune Messiah")
    assert client.calls[1][1]["variables"] == {"id": 1}
