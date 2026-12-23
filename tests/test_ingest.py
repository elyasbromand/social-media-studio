import asyncio
import socket
import sqlite3

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from studio import ingest
from studio.main import create_app


URL = "https://blog.example:8443/notes?q=one#reader"


@pytest.fixture
def upstream(monkeypatch):
    original = ingest.import_article

    def configure(handler, addresses=("93.184.216.34",)):
        async def resolve(loop, host, port, **kwargs):
            assert (host, port) == ("blog.example", 8443)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))
                for address in addresses
            ]

        async def fetch(value):
            return await original(value, transport=httpx.MockTransport(handler))

        monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
        monkeypatch.setattr(ingest, "import_article", fetch)

    return configure


def test_import_pins_request_and_survives_upstream_loss(tmp_path, upstream, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://localhost:9")
    monkeypatch.setenv("SSL_CERT_FILE", "missing.pem")
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == "https://93.184.216.34:8443/notes?q=one"
        assert request.headers["host"] == "blog.example:8443"
        assert request.headers["accept-encoding"] == "identity"
        assert request.extensions["sni_hostname"] == "blog.example"
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text="<head><title>Tab title</title><body><nav>Menu</nav>"
                 "<article><h1>Pages</h1><script>skip()</script>"
                 "<p>Faster\n   <em>&amp;</em>\n   smaller.</p>"
                 "<p>Next paragraph.</p></article><p>Related</p></body>",
        )

    upstream(handler)
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        response = client.post("/posts", json={"url": URL})
        assert response.status_code == 201
        post = response.json()
        assert post == {
            "id": 1, "markdown": "Pages\n\nFaster & smaller.\n\nNext paragraph.", "source_url": URL
        }

    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    upstream(offline)
    with TestClient(create_app(path)) as client:
        assert client.post("/posts", json={"url": URL}).status_code == 502
        assert client.get("/posts/1").json() == post
        assert client.get("/posts/2").status_code == 404
    assert len(requests) == 1


@pytest.mark.parametrize("body", [
    {"url": "https://127.0.0.1/"},
    {"url": "https://[ff02::1]/"},
    {"url": "https://[::ffff:127.0.0.1]/"},
    {"url": "https://[2002:7f00:1::1]/"},
    {"url": "http://blog.example:8443/"},
    {"url": "https://user@blog.example:8443/"},
    {"url": "https://blog.example%2e:8443/"},
    {"url": URL, "markdown": "Markdown"},
    {"url": URL, "markdown": None},
    {"url": " "},
])
def test_invalid_input_never_sends_request_or_stores_post(tmp_path, upstream, body):
    upstream(lambda request: pytest.fail("Unexpected HTTP request"))
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        assert client.post("/posts", json=body).status_code == 422
        assert client.get("/posts/1").status_code == 404


def test_mixed_dns_answers_are_rejected(tmp_path, upstream):
    upstream(lambda request: pytest.fail("Unexpected HTTP request"), ("93.184.216.34", "10.0.0.1"))
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        assert client.post("/posts", json={"url": URL}).status_code == 422
        assert client.get("/posts/1").status_code == 404


def test_import_preserves_preformatted_indentation(tmp_path, upstream):
    upstream(lambda request: httpx.Response(
        200,
        headers={"content-type": "text/html"},
        text="<p>Before</p><pre>  if ready:\n    <code>run()</code></pre><p>After</p>",
    ))
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        post = client.post("/posts", json={"url": URL})
        assert post.status_code == 201
        assert post.json()["markdown"] == "Before\n\n  if ready:\n    run()\n\nAfter"


class ArticleStream(httpx.AsyncByteStream):
    def __init__(self, delay):
        self.delay = delay

    async def __aiter__(self):
        for _ in range(20):
            await asyncio.sleep(self.delay)
            yield b"12345"


@pytest.mark.parametrize(("case", "status", "detail"), [
    ("size", 502, "Article exceeds the size limit"),
    ("slow", 504, "Article request timed out"),
    ("redirect", 502, "Could not fetch article text"),
    ("malformed redirect", 502, "Could not fetch article text"),
    ("binary", 502, "Unsupported article content type"),
    ("charset", 502, "Unsupported article character encoding"),
    ("malformed charset", 502, "Unsupported article character encoding"),
    ("malformed html", 502, "Article HTML could not be parsed"),
    ("partial", 502, "Could not fetch article text"),
    ("compressed", 502, "Compressed article responses are unsupported"),
])
def test_failed_fetch_leaves_no_row(tmp_path, upstream, monkeypatch, case, status, detail):
    if case == "slow":
        monkeypatch.setattr(ingest, "TIMEOUT_SECONDS", 0.08)
    if case == "size":
        monkeypatch.setattr(ingest, "MAX_BYTES", 8)
    requests = []

    def handler(request):
        requests.append(request)
        if case == "redirect":
            return httpx.Response(302, headers={"location": "https://127.0.0.1/"})
        if case == "malformed redirect":
            return httpx.Response(302, headers={"location": "https://[:::"})
        if case == "partial":
            return httpx.Response(206, headers={"content-type": "text/plain"}, text="Partial")
        if case == "malformed html":
            return httpx.Response(
                200, headers={"content-type": "text/html"}, text="<p>&#" + "1" * 4500 + ";"
            )
        headers = {"content-type": "application/zip" if case == "binary" else "text/plain"}
        if case == "charset":
            headers["content-type"] += "; charset=base64"
        if case == "malformed charset":
            headers["content-type"] += "; charset*=UTF-8''utf8%00"
        if case == "compressed":
            headers["content-encoding"] = "gzip"
        return httpx.Response(200, headers=headers, stream=ArticleStream(0.02 if case == "slow" else 0))

    upstream(handler)
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        response = client.post("/posts", json={"url": URL})
        assert (response.status_code, response.json()) == (status, {"detail": detail})
        assert client.get("/posts/1").status_code == 404
    assert len(requests) == 1


def test_upgrades_existing_database(tmp_path, upstream):
    path = tmp_path / "studio.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE posts (id INTEGER PRIMARY KEY, markdown TEXT NOT NULL, seed_key UNIQUE)"
        )
        connection.execute("INSERT INTO posts VALUES (7, 'Legacy article', 'sample')")
    upstream(lambda request: httpx.Response(200, headers={"Content-Type": "text/markdown"}, text="# New\n"))
    with TestClient(create_app(path)) as client:
        assert client.get("/posts/7").json() == {"id": 7, "markdown": "Legacy article"}
        result = client.post("/posts", json={"url": URL})
        assert result.status_code == 201
        assert result.json() == {"id": 8, "markdown": "# New\n", "source_url": URL}
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT seed_key FROM posts WHERE id=7").fetchone() == ("sample",)
