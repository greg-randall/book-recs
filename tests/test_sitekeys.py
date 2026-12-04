"""Offline tests for collecting the sites' public keys. All the keys and addresses are made up."""

import json

import pytest
import requests

import sitekeys
from sources import common
from sources.common import SourceError

NAME = "whatshouldireadnext"
OLD = {"key": "old-key", "url": "https://old.typesense.net/s"}


class Browser:
    def __init__(self, monkeypatch, fails=False):
        self.opened, self.fails = 0, fails
        monkeypatch.setattr(sitekeys.browser, "capture_header", self)

    def __call__(self, page, header, host, type_into, headless):
        self.opened += 1
        if self.fails:
            raise RuntimeError("no browser")
        return "https://new.typesense.net/s", "new-key"


def save_old():
    sitekeys.PATH.write_text(json.dumps({NAME: OLD}))


def saved_key():
    return json.loads(sitekeys.PATH.read_text())[NAME]["key"]


class Site:
    """Answers only the keys in `good`; any other gets `error`."""

    def __init__(self, *good, error=None):
        self.good, self.error, self.tried = good, error or SourceError("HTTP 401", 401), []

    def __call__(self, url, key):
        self.tried.append(key)
        if key not in self.good:
            raise self.error
        return "answer"


def test_a_key_is_collected_when_there_is_none_and_saved(monkeypatch):
    browser = Browser(monkeypatch)
    assert sitekeys.with_key(NAME, {}, Site("new-key")) == "answer"
    assert browser.opened == 1 and saved_key() == "new-key"


def test_a_saved_key_that_works_opens_nothing():
    save_old()
    assert sitekeys.with_key(NAME, {}, Site("old-key")) == "answer"


@pytest.mark.parametrize("error", [SourceError("no", 401), SourceError("no", 403), SourceError("no", 404),
                                   SourceError("no", unreachable=True)])
def test_a_refused_key_or_address_is_collected_again_and_retried(monkeypatch, error):
    save_old()
    browser, site = Browser(monkeypatch), Site("new-key", error=error)
    assert sitekeys.with_key(NAME, {}, site) == "answer"
    assert site.tried == ["old-key", "new-key"] and browser.opened == 1 and saved_key() == "new-key"


@pytest.mark.parametrize("error", [SourceError("slow"), SourceError("broken", 500), SourceError("busy", 429)])
def test_a_slow_or_failing_server_keeps_the_key(error):
    save_old()
    site = Site(error=error)
    with pytest.raises(SourceError, match=str(error)):
        sitekeys.with_key(NAME, {}, site)
    assert site.tried == ["old-key"] and saved_key() == "old-key"


def test_one_retry_only_and_no_second_browser(monkeypatch):
    save_old()
    browser, site = Browser(monkeypatch), Site()
    with pytest.raises(SourceError, match="failed too.*by hand"):
        sitekeys.with_key(NAME, {}, site)
    assert site.tried == ["old-key", "new-key"]
    with pytest.raises(SourceError, match="already collected"):
        sitekeys.with_key(NAME, {}, site)
    assert browser.opened == 1


def test_when_collecting_fails_the_old_key_is_kept_and_not_tried_again(monkeypatch):
    save_old()
    browser = Browser(monkeypatch, fails=True)
    for _ in range(2):
        with pytest.raises(SourceError, match="(?s)HTTP 401.*could not collect.*no browser.*by hand"):
            sitekeys.with_key(NAME, {}, Site())
    assert browser.opened == 1 and saved_key() == "old-key"


def test_config_overrides_the_saved_key_until_it_is_refused(monkeypatch):
    save_old()
    settings = {"typesense_key": "mine", "typesense_url": "https://mine.typesense.net/s"}
    assert sitekeys.with_key(NAME, settings, Site("mine")) == "answer"
    Browser(monkeypatch)
    site = Site("new-key")
    sitekeys.with_key(NAME, settings, site)
    sitekeys.with_key(NAME, settings, site)
    assert site.tried == ["mine", "new-key", "new-key"]


@pytest.mark.parametrize("host, ok", [("abc.appsync-api.us-east-1.amazonaws.com", True),
                                      ("appsync-api.example.com", False)])
def test_a_key_is_only_taken_from_the_expected_hosts(host, ok):
    assert sitekeys.SITES["goodreads"]["host"](host) is ok


@pytest.mark.parametrize("impersonate", ["chrome", None])
def test_a_name_that_does_not_resolve_is_marked(impersonate):
    client = common.Client("x", {"delay_seconds": 0, "impersonate": impersonate}, timeout=20)
    with pytest.raises(SourceError) as caught:
        client.get_json("https://no-such-host.invalid/x")
    assert caught.value.unreachable and caught.value.status is None


def test_a_failure_status_is_recorded():
    reply = requests.Response()
    reply.status_code, reply._content = 403, b"no"
    session = type("S", (), {"request": lambda self, *a, **k: reply})()
    with pytest.raises(SourceError) as caught:
        common.Client("x", {"delay_seconds": 0}, session=session).get_json("https://x/y")
    assert caught.value.status == 403
