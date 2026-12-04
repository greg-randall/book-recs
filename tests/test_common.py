import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import curl_cffi.requests
import pytest
import requests

from book import Book, SearchResult, SimilarResult
from sources import common
from tests.helpers import saved_reply
from sources.common import Client, SourceError, cli, load_config, log, make_session


class FakeResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text

    def json(self):
        return json.loads(self.text)


class FakeSession:
    def __init__(self, status_code=200, text="{}", raises=None):
        self.status_code, self.text, self.raises = status_code, text, raises
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.raises:
            raise self.raises
        return FakeResponse(self.status_code, self.text)


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def fresh_pacing():
    Client._last_request.clear()


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(common.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(common.time, "sleep", fake.sleep)
    return fake


def test_get_json_sends_params_headers_and_timeout():
    session = FakeSession(200, '{"a": 1}')
    client = Client("audible", {"delay_seconds": 0}, timeout=7, session=session)
    assert client.get_json("https://example.test", {"q": "x"}, {"h": "v"}) == {"a": 1}
    sent = {"params": {"q": "x"}, "headers": {"h": "v"}, "timeout": 7}
    assert session.calls == [("GET", "https://example.test", sent)]


def test_post_json_sends_body_and_headers():
    session = FakeSession(200, '{"a": 1}')
    client = Client("goodreads", {"delay_seconds": 0}, session=session)
    assert client.post_json("https://example.test", {"query": "q"}, {"X-Api-Key": "k"}) == {"a": 1}
    sent = {"json": {"query": "q"}, "headers": {"X-Api-Key": "k"}, "timeout": 60}
    assert session.calls == [("POST", "https://example.test", sent)]


def test_html_with_200_is_a_source_error():
    client = Client("audible", {"delay_seconds": 0}, session=FakeSession(200, "<html>blocked</html>"))
    with pytest.raises(SourceError, match="not JSON, saved to") as error:
        client.get_json("https://example.test")
    assert "blocked" in saved_reply(str(error.value))


def test_401_names_config():
    client = Client("goodreads", {"delay_seconds": 0}, session=FakeSession(401, "nope"))
    with pytest.raises(SourceError, match="401.*config.yaml.*nope"):
        client.post_json("https://example.test", {})


def test_http_error_keeps_the_whole_body():
    body = "start " + "x" * 20000 + " end"
    client = Client("audible", {"delay_seconds": 0}, session=FakeSession(503, body))
    with pytest.raises(SourceError) as caught:
        client.get_json("https://example.test")
    assert "audible" in str(caught.value) and "503" in str(caught.value) and body in str(caught.value)


@pytest.mark.parametrize("error", [
    requests.ConnectionError("no route"),
    requests.Timeout("no route"),
    curl_cffi.requests.exceptions.Timeout("no route"),
    curl_cffi.requests.exceptions.DNSError("no route"),
    curl_cffi.CurlError("no route"),
])
def test_network_errors_are_source_errors(error):
    client = Client("audible", {"delay_seconds": 0}, session=FakeSession(raises=error))
    with pytest.raises(SourceError, match="audible.*no route"):
        client.get_json("https://example.test")


def test_pacing(clock):
    client = Client("audible", {"delay_seconds": 1}, session=FakeSession())
    client.get_json("https://example.test")
    client.get_json("https://example.test")
    assert clock.sleeps == [pytest.approx(1)]


def test_pacing_only_sleeps_for_the_time_left(clock):
    client = Client("audible", {"delay_seconds": 1}, session=FakeSession())
    client.get_json("https://example.test")
    clock.now += 0.75
    client.get_json("https://example.test")
    clock.now += 5
    client.get_json("https://example.test")
    assert clock.sleeps == [pytest.approx(0.25)]


def test_pacing_is_per_source_and_covers_new_clients_and_failures(clock):
    failing = Client("audible", {"delay_seconds": 1}, session=FakeSession(500, "bad"))
    with pytest.raises(SourceError):
        failing.get_json("https://example.test")
    Client("goodreads", {"delay_seconds": 1}, session=FakeSession()).get_json("https://example.test")
    assert clock.sleeps == []
    Client("audible", {"delay_seconds": 1}, session=FakeSession()).get_json("https://example.test")
    assert clock.sleeps == [pytest.approx(1)]


def test_session_kinds():
    chrome = make_session({"impersonate": "chrome"})
    assert isinstance(chrome, curl_cffi.requests.Session) and chrome.impersonate == "chrome"
    plain = make_session({"impersonate": None, "user_agent": "u"})
    assert isinstance(plain, requests.Session) and plain.headers["user-agent"] == "u"


def test_client_builds_its_session_from_settings():
    assert isinstance(Client("audible", {"impersonate": "chrome", "delay_seconds": 0}).session,
                      curl_cffi.requests.Session)


class EchoHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        sent = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/html":
            reply = "<html>blocked</html>"
        else:
            reply = json.dumps({"key": self.headers["X-Api-Key"], "agent": self.headers["User-Agent"], "sent": sent})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(reply.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def local_url(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("settings, agent", [
    ({"impersonate": "chrome", "delay_seconds": 0}, "Chrome"),
    ({"impersonate": None, "user_agent": "book-recs test", "delay_seconds": 0}, "book-recs test"),
])
def test_real_sessions_against_a_local_server(local_url, settings, agent):
    client = Client("local", settings)
    reply = client.post_json(local_url, {"q": 1}, {"X-Api-Key": "k"})
    assert reply["key"] == "k" and agent in reply["agent"] and json.loads(reply["sent"]) == {"q": 1}
    with pytest.raises(SourceError, match="200: response is not JSON, saved to") as error:
        client.post_json(f"{local_url}/html", {})
    assert "blocked" in saved_reply(str(error.value))


@pytest.mark.parametrize("impersonate", ["chrome", None])
def test_real_connection_failure_is_a_source_error(impersonate, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    client = Client("local", {"impersonate": impersonate, "delay_seconds": 0}, timeout=5)
    with pytest.raises(SourceError, match="local request failed"):
        client.get_json("http://127.0.0.1:1")


def failure_text(client, url, headers=None):
    """The SourceError from one request, as its message plus the traceback that would be printed."""
    with pytest.raises(SourceError) as caught:
        client.post_json(url, {}, headers)
    error = caught.value
    return str(error) + "".join(traceback.format_exception(type(error), error, error.__traceback__))


@pytest.mark.parametrize("impersonate", ["chrome", None])
@pytest.mark.parametrize("where", ["request", "session"])
@pytest.mark.parametrize("value", [
    "Bearer FAKETOKEN123\n", " FAKETOKEN123", "FAKETOKEN123\r\nx: y", "Bearer FAKETOKEN123\u2026"])
def test_bad_token_never_appears_in_errors(impersonate, where, value, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    client = Client("local", {"impersonate": impersonate, "delay_seconds": 0}, timeout=5)
    headers = {"authorization": value}
    if where == "session":
        client.session.headers["authorization"] = value
        headers = None
    assert "FAKETOKEN123" not in failure_text(client, "http://127.0.0.1:1", headers)


@pytest.mark.parametrize("impersonate", ["chrome", None])
def test_non_latin_1_key_is_a_source_error(local_url, impersonate):
    client = Client("local", {"impersonate": impersonate, "delay_seconds": 0})
    text = failure_text(client, local_url, {"X-Api-Key": "FAKEKEY456\u2026"})
    assert "local request could not be sent (UnicodeEncodeError)" in text
    assert "FAKEKEY456" not in text and "\u2026" not in text and "\\u2026" not in text


def test_non_latin_1_session_header_is_a_source_error(local_url):
    client = Client("local", {"impersonate": None, "user_agent": "FAKEAGENT\u2026", "delay_seconds": 0})
    text = failure_text(client, local_url, {"X-Api-Key": "k"})
    assert "could not be sent" in text and "FAKEAGENT" not in text


@pytest.mark.parametrize("error", [
    ValueError("Invalid header value b'FAKETOKEN123'"),
    requests.exceptions.InvalidHeader("in header value: 'FAKETOKEN123'"),
    curl_cffi.CurlError("Failed to setopt [b'authorization: Bearer FAKETOKEN123']"),
    requests.ConnectionError("sent Bearer FAKETOKEN123"),
])
def test_library_errors_that_quote_a_header_are_cleaned(error):
    client = Client("x", {"delay_seconds": 0}, session=FakeSession(raises=error))
    assert "FAKETOKEN123" not in failure_text(client, "https://example.test", {"authorization": "Bearer FAKETOKEN123"})


@pytest.mark.parametrize("status", [200, 401, 500])
@pytest.mark.parametrize("where", ["request", "session"])
def test_a_body_that_echoes_the_token_is_cleaned_but_otherwise_whole(status, where):
    session = FakeSession(status, "start Bearer FAKETOKEN123 middle FAKETOKEN123 end")
    headers = {"Authorization": "Bearer FAKETOKEN123"}
    session.headers = headers if where == "session" else {}
    client = Client("x", {"delay_seconds": 0}, session=session)
    text = failure_text(client, "https://example.test", headers if where == "request" else None)
    assert "FAKETOKEN123" not in text
    if status == 200:  # not JSON, so the reply is in a file
        text = saved_reply(text)
        assert "FAKETOKEN123" not in text
    assert "start <header value removed> middle <header value removed> end" in text


def test_default_session_headers_are_left_in_error_bodies():
    session = requests.Session()
    session.request = FakeSession(500, "Accept: */* Connection: keep-alive").request
    client = Client("x", {"delay_seconds": 0}, session=session)
    assert "Accept: */* Connection: keep-alive" in failure_text(client, "https://example.test")


def test_config_has_sections():
    config = load_config()
    for name in ("goodreads", "audible", "hardcover"):
        assert {"max_similar", "delay_seconds"} <= set(config[name])
        assert ("impersonate" in config[name]) != (name == "librarything")  # browser only, so no use for it
    assert config["goodreads"]["impersonate"] == config["audible"]["impersonate"] == "chrome"
    assert config["goodreads"]["max_similar"] is None and config["audible"]["max_similar"] == 50
    hardcover = config["hardcover"]
    assert hardcover["impersonate"] is None and hardcover["max_similar"] is None
    assert hardcover["user_agent"] == "book-recs personal script"
    assert hardcover["url"] == "https://api.hardcover.app/v1/graphql"
    assert hardcover["token_variable"] == "HARDCOVER_API_KEY" and hardcover["search_results"] == 10
    assert [config[n]["delay_seconds"] for n in ("goodreads", "audible", "hardcover")] == [1, 1, 1]
    assert config["goodreads"]["page_size"] == 20 and config["timeout_seconds"] == 60


def test_load_config_from_a_path(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("a: é\n", encoding="utf-8")
    assert load_config(path) == {"a": "é"}


def test_log_goes_to_stderr(capsys):
    log("hello")
    assert capsys.readouterr() == ("", "hello\n")


class FakeModule:
    def __init__(self, error=None, raises=None):
        self.error, self.raises = error, raises
        self.calls = []

    def _books(self):
        return [Book(rank=1, id="1", title="Les Misérables", authors=["Victor Hugo"])]

    def search(self, title, author=None):
        self.calls.append(("search", title, author))
        return SearchResult(source="fake", error=self.error, results=self._books())

    def similar(self, title, author=None):
        self.calls.append(("similar", title, author))
        if self.raises:
            raise self.raises
        return SimilarResult(source="fake", error=self.error, results=self._books())

    def similar_to(self, book_id):
        self.calls.append(("similar_to", book_id))
        return SimilarResult(source="fake", error=self.error)


@pytest.mark.parametrize("argv, call", [
    (["Project", "Hail", "Mary"], ("similar", "Project Hail Mary", None)),
    (["Dune", "-a", "Frank Herbert"], ("similar", "Dune", "Frank Herbert")),
    (["Dune", "--author", "Herbert", "--search"], ("search", "Dune", "Herbert")),
    (["--id", "427578"], ("similar_to", "427578")),
])
def test_cli_calls_the_module(argv, call, capsys):
    module = FakeModule()
    assert cli(module, argv) == 0
    assert module.calls == [call]
    assert json.loads(capsys.readouterr().out)["source"] == "fake"


def test_cli_prints_the_whole_result_unescaped(capsys):
    assert cli(FakeModule(), ["x"]) == 0
    out = capsys.readouterr().out
    assert "Les Misérables" in out
    assert json.loads(out) == SimilarResult(source="fake", results=FakeModule()._books()).to_dict()


@pytest.mark.parametrize("argv", [["x"], ["x", "--search"], ["--id", "1"]])
def test_cli_returns_1_when_error_is_set(argv, capsys):
    assert cli(FakeModule(error="broken"), argv) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "broken"


@pytest.mark.parametrize("error", [
    SourceError("boom"), requests.ConnectionError("boom"), curl_cffi.requests.exceptions.Timeout("boom")])
def test_cli_reports_escaped_request_errors(error, capsys):
    assert cli(FakeModule(raises=error), ["x"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "boom" in captured.err


@pytest.mark.parametrize("argv", [
    [], ["--search"], ["x", "--id", "1"], ["--id", "1", "-a", "y"], ["--id", "1", "--search"]])
def test_cli_rejects_arguments_it_would_ignore(argv):
    module = FakeModule()
    with pytest.raises(SystemExit) as caught:
        cli(module, argv)
    assert caught.value.code == 2 and module.calls == []
