"""Offline tests for browser fetching and the two sources that need it. Pages are cut from real ones."""

from pathlib import Path

import pytest

import browser
from sources import common, librarything, whatshouldireadnext

FIXTURES = Path(__file__).parent / "fixtures"


class Pages:
    def __init__(self, name):
        self.page = (FIXTURES / name).read_text(encoding="utf-8")
        self.asked = []

    def get_text(self, url, params=None, headers=None, wait_for=None):
        self.asked.append(url)
        return self.page


def test_page_is_fetched_once(tmp_path, monkeypatch):
    loads = []
    monkeypatch.setattr(browser, "_load", lambda *a: loads.append(a) or ("<p>hi</p>", 200, True))
    assert browser.fetch_page("https://x.test/a?b=1", cache_dir=tmp_path) == "<p>hi</p>"
    assert browser.fetch_page("https://x.test/a?b=1", cache_dir=tmp_path) == "<p>hi</p>"
    assert len(loads) == 1
    assert browser.cache_path("https://x.test/a?b=2", tmp_path) != browser.cache_path("https://x.test/a?b=1", tmp_path)


@pytest.mark.parametrize("status, complete", [(403, True), (200, False)])
def test_bad_pages_are_not_saved(tmp_path, monkeypatch, status, complete):
    monkeypatch.setattr(browser, "_load", lambda *a: ("x", status, complete))
    if status >= 400:
        with pytest.raises(browser.BrowserError, match="403"):
            browser.fetch_page("https://x.test", cache_dir=tmp_path)
    else:
        assert browser.fetch_page("https://x.test", cache_dir=tmp_path) == "x"
    assert list(tmp_path.iterdir()) == []


def test_client_uses_the_browser(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(common, "PAGE_CACHE", tmp_path)
    monkeypatch.setattr(browser, "fetch_page", lambda *a: seen.append(a) or "page")
    client = common.Client("librarything", {"delay_seconds": 0, "fetch": "browser", "impersonate": None})
    assert client.get_text("https://x.test/s", {"q": "a b"}, wait_for="p.item") == "page"
    assert seen[0][:3] == ("https://x.test/s?q=a+b", "p.item", tmp_path / "librarything")

    def fail(*a):
        raise browser.BrowserError("a bot check did not clear")

    monkeypatch.setattr(browser, "fetch_page", fail)
    with pytest.raises(common.SourceError, match="bot check"):
        client.get_text("https://x.test/s")


def test_librarything_search():
    result = librarything.search("the hobbit", client=Pages("librarything_search.html"))
    assert result.error is None
    first = result.results[0]
    assert (first.id, first.title, first.authors) == ("3206242", "The Hobbit", ["J. R. R. Tolkien"])


def test_librarything_recommendations():
    result = librarything.similar_to("6446", client=Pages("librarything_work.html"))
    assert result.error is None
    assert (result.matched.title, result.matched.authors) == ("Fantastic Mr. Fox", ["Roald Dahl"])
    lists = [b.raw["list"] for b in result.results]
    assert lists[:3] == ["automatic"] * 3 and "member" in lists
    assert all(b.raw["recommended_by"] for b in result.results if b.raw["list"] == "member")


def test_wsirn_recommendations():
    result = whatshouldireadnext.similar_to("fantastic-mr-fox-854338", client=Pages("wsirn_book.html"))
    assert result.error is None and result.available == 5
    assert [b.title for b in result.results] == [
        "Mrs. Frisby and the Rats of Nimh", "The Borrowers", "The Wind in the Willows", "The Rescuers", "Bunnicula"]
    assert result.results[0].authors == ["Robert C. O'Brien"]
    assert result.results[0].id == "mrs-frisby-and-the-rats-of-nimh-102285"
    assert result.results[3].url is None and result.results[3].id == "The Rescuers"
    assert (result.matched.title, result.matched.authors) == ("Fantastic Mr Fox", ["Roald Dahl"])


def test_librarything_cleanup(capsys):
    rows = "".join(f'<p class="item"><a href="/work/{i}/t/x">{title}</a></p><p class="si">x</td>'
                   for i, title in enumerate(["Dune [2021 film]", "Dune", "Dune [video game]",
                                              "Dune [author/director unknown]", "Emma [1996 TV movie]"], 1))

    class Page:
        def get_text(self, *args, **kwargs):
            return rows

    result = librarything.search("dune", client=Page())
    assert [(b.rank, b.title) for b in result.results] == [(1, "Dune"), (2, "Dune [author/director unknown]")]
    assert result.error is None
    assert "left out 'Dune [2021 film]'" in capsys.readouterr().err


def test_extra_fields_are_filled():
    first = librarything.search("the hobbit", client=Pages("librarything_search.html")).results[0]
    assert first.readers_count > 1000 and 0 < first.rating <= 5
    book = whatshouldireadnext.similar_to("x", client=Pages("wsirn_book.html")).results[0]
    assert book.cover_url.startswith("https://")


@pytest.mark.parametrize("value, code", [("English", "en"), ("english", "en"), ("Malay", "ms"), ("es", "es"),
                                         ("unk", None), (None, None), ("not a tongue", "not a tongue")])
def test_language_codes(value, code):
    assert common.language_code("x", value) == code
