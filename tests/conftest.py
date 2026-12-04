import pytest

import replies
import sitekeys
from sources import common


@pytest.fixture(autouse=True)
def raw_responses_stay_out_of_the_project(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(common, "RAW_DIR", tmp_path_factory.mktemp("raw"))


@pytest.fixture(autouse=True)
def saved_replies_stay_out_of_the_project(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(replies, "CACHE", tmp_path_factory.mktemp("replies"))
    monkeypatch.setattr(replies, "FRESH", False)


@pytest.fixture(autouse=True)
def no_key_is_collected_or_read(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(sitekeys, "PATH", tmp_path_factory.mktemp("keys") / "keys.json")
    monkeypatch.setattr(sitekeys, "_collected", {})

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to open a browser for a key")

    monkeypatch.setattr(sitekeys.browser, "capture_header", refuse)
