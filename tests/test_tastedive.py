"""Offline tests for TasteDive. The responses are made up, in the shape the API sends."""

import pytest

from book import Book, SearchResult, SimilarResult
from resolve import resolve
from sources import common, tastedive

KEY = "secret key/123"
ANSWER = {"similar": {"info": [{"name": "Some Book", "type": "book"}],
                      "results": [{"name": "Another Book", "description": "d"}, {"name": "A Third"}]}}


class Answers:
    def __init__(self, answer=ANSWER):
        self.answer, self.sent = answer, []

    def get_json(self, url, params=None, headers=None):
        self.sent.append(params)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture(autouse=True)
def key(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f'TASTEDIVE_API_KEY="{KEY}"\n')
    monkeypatch.setattr(tastedive, "ENV_PATH", env)
    monkeypatch.setattr(common, "RAW_DIR", tmp_path / "raw")
    return tmp_path


def test_similar(key):
    client = Answers()
    result = tastedive.similar("some book", "Anyone", client=client)
    assert result.error is None
    assert result.matched.title == "Some Book"
    assert [(b.title, b.authors, b.description) for b in result.results] == [("Another Book", [], "d"),
                                                                             ("A Third", [], None)]
    assert client.sent[-1]["q"] == "book:Some Book" and "limit" not in client.sent[-1]


@pytest.mark.parametrize("answer", [
    common.SourceError("tastedive request failed: https://x?k=secret+key%2F123 " + KEY),
    {"error": f"bad key {KEY}"}, {"odd": 1}, []])
def test_failures_do_not_show_the_key(answer, key):
    result = tastedive.similar_to("x", client=Answers(answer))
    assert result.error and KEY not in result.error and "secret+key" not in result.error
    assert all(KEY not in p.read_text() for p in (key / "raw").rglob("*.txt"))


def test_colons_and_commas_are_not_sent_but_names_keep_them():
    client = Answers({"similar": {"info": [{"name": "A: B (C, #1)"}], "results": [{"name": "D: E, F"}]}})
    result = tastedive.similar_to("A:B (C, #1)", client=client)
    assert client.sent[-1]["q"] == "book:A B (C #1)"
    assert result.matched.id == "A: B (C, #1)" and [b.title for b in result.results] == ["D: E, F"]


class Fake:
    def __init__(self, name, *candidates):
        self.NAME, self.candidates = name, list(candidates)

    def search(self, title, author=None):
        return SearchResult(source=self.NAME, results=self.candidates)

    def similar_to(self, book_id, matched=None):
        return SimilarResult(source=self.NAME, matched=matched)


def b(title, *authors):
    return Book(rank=1, id=title, title=title, authors=list(authors))


@pytest.mark.parametrize("author", [None, "A"])
def test_a_source_without_authors_joins_but_does_not_vote(author):
    sources = [Fake("one", b("Emma", "A")), Fake("two", b("Emma", "A")), Fake("bare", b("Emma"))]
    output = resolve("Emma", author, sources=sources)
    assert output["status"] == "agreed" and output["agreeing_sources"] == ["one", "two", "bare"]
    sources[2] = Fake("bare", b("Emma and Others"))
    output = resolve("Emma", author, sources=sources)
    assert output["status"] == "agreed" and output["agreeing_sources"] == ["one", "two"]


class Listing(Fake):
    def __init__(self, name, candidate, *similar):
        super().__init__(name, candidate)
        self.similar = [b(t) for t in similar]

    def similar_to(self, book_id, matched=None):
        return SimilarResult(source=self.NAME, matched=matched, results=self.similar)


@pytest.mark.parametrize("theirs, shared", [(("Dubliners", "Self Help"), 1), (("Self Help",), 0)])
def test_a_title_only_list_is_marked_and_checked(theirs, shared, capsys):
    sources = [Listing("one", b("Emma", "A"), "Dubliners: Stories"), Listing("two", b("Emma", "A")),
               Listing("bare", b("Emma"), *theirs)]
    results = resolve("Emma", sources=sources)["results"]
    assert (results["bare"]["matched_on_title_only"], results["bare"]["shared_with_others"]) == (True, shared)
    assert (results["one"]["matched_on_title_only"], results["one"]["shared_with_others"]) == (False, None)
    assert ("different book of the same name" in capsys.readouterr().err) is (shared == 0)
