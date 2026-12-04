"""Offline tests for the saved replies. All the data is made up."""

import json
import os
import time

import pytest

import browser
import replies
from sources import common


class Reply:
    status_code, ok = 200, True

    def __init__(self, text):
        self.text = text

    def json(self):
        return json.loads(self.text)


class Session:
    def __init__(self, *texts):
        self.texts, self.sent = list(texts), 0

    def request(self, method, url, **kwargs):
        self.sent += 1
        return Reply(self.texts.pop(0))


def client(session, days=30):
    return common.Client("site", {"delay_seconds": 0, "cache_days": days}, session=session)


def files():
    return sorted(replies.CACHE.glob("*/*.json"))


def age(path, days):
    stem, when = path.stem.rsplit("_", 1)
    path.rename(path.with_name(f"{stem}_{int(when) - days * 86400}.json"))


def test_a_repeated_request_is_not_sent_again():
    session = Session('{"n": 1}')
    first, second = client(session).get_json("https://x/y", {"q": "Dune"}), client(session)
    assert second.get_json("https://x/y", {"q": "Dune"}) == first == {"n": 1} and session.sent == 1
    assert files()[0].parent.name == "site" and files()[0].name.startswith("y_Dune_")


def test_the_body_tells_posts_to_one_address_apart():
    session = Session('{"n": 1}', '{"n": 2}')
    one = client(session).post_json("https://x/graphql", {"variables": {"id": "1"}})
    two = client(session).post_json("https://x/graphql", {"variables": {"id": "2"}})
    assert (one, two, session.sent) == ({"n": 1}, {"n": 2}, 2)


def test_an_old_reply_is_asked_for_again_and_kept():
    session = Session('{"n": 1}', '{"n": 2}')
    client(session).get_json("https://x/y")
    age(files()[0], 31)
    assert client(session).get_json("https://x/y") == {"n": 2} and len(files()) == 2
    assert client(session).get_json("https://x/y") == {"n": 2} and session.sent == 2


def test_fresh_asks_again(monkeypatch):
    session = Session('{"n": 1}', '{"n": 2}')
    client(session).get_json("https://x/y")
    monkeypatch.setattr(replies, "FRESH", True)
    assert client(session).get_json("https://x/y") == {"n": 2} and len(files()) == 2


@pytest.mark.parametrize("text", ['{"errors": [{"message": "busy"}]}', '{"error": "no"}'])
def test_a_reply_reporting_an_error_is_not_saved(text):
    client(Session(text)).get_json("https://x/y")
    assert files() == []


def test_a_page_that_is_not_json_is_not_saved():
    assert client(Session("<html>wait</html>")).get_text("https://x/y") == "<html>wait</html>" and files() == []


def test_keys_are_neither_saved_nor_part_of_the_name():
    session = Session('{"echo": "SEKRET1 TOKEN22"}')
    headers = {"Authorization": "Bearer TOKEN22"}
    client(session).get_json("https://x/y", {"q": "a", "k": "SEKRET1"}, headers)
    saved = files()[0]
    assert "SEKRET1" not in saved.name + saved.read_text() and "TOKEN22" not in saved.read_text()
    client(session).get_json("https://x/y", {"q": "a", "k": "ANOTHER"})  # a new key still finds it
    assert session.sent == 1


def test_nothing_is_saved_without_a_number_of_days():
    client(Session('{"n": 1}'), days=None).get_json("https://x/y")
    assert files() == []


def test_the_newest_page_young_enough_is_used(tmp_path):
    url, now = "https://x/book?id=1", int(time.time())
    undated, older = browser.cache_path(url, tmp_path), browser.cache_path(url, tmp_path, now - 40 * 86400)
    undated.write_text("undated")
    os.utime(undated, (now - 50 * 86400,) * 2)
    older.write_text("older")
    assert browser.saved_page(url, tmp_path, 30) is None and browser.saved_page(url, tmp_path) == older
    browser.cache_path(url, tmp_path, now).write_text("new")
    assert browser.fetch_page(url, cache_dir=tmp_path, max_age_days=30) == "new"
    assert browser.saved_page("https://x/book?id=2", tmp_path) is None
