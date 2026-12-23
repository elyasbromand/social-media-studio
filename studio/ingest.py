import asyncio
import codecs
import re
import socket
from email.message import Message
from html.parser import HTMLParser
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from itertools import chain
from urllib.parse import urlsplit

import httpx2 as httpx


MAX_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 10
TEXT_TYPES = {"text/html", "text/plain", "text/markdown"}
TEXT_ENCODINGS = {"ascii", "utf-8", "utf-8-sig", "iso8859-1", "cp1252"}
AUTHORITY = re.compile(r"(?:[\w.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?")
IPV6_GLOBAL_UNICAST = ip_network("2000::/3")
IPV6_PROTOCOL_ASSIGNMENTS = ip_network("2001::/23")
IPV6_DOCUMENTATION = ip_network("3fff::/20")
IPV4_PROTOCOL_ASSIGNMENTS = ip_network("192.0.0.0/24")
IPV4_RELAY = ip_network("192.88.99.0/24")


class ImportFailure(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.status_code = status_code


def _parse_url(value: str) -> httpx.URL:
    try:
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not AUTHORITY.fullmatch(parts.netloc)
            or any(character.isspace() or ord(character) < 32 for character in value)
            or "\\" in value
            or parts.port == 0
        ):
            raise ValueError
        url = httpx.URL(value)
        if not url.raw_host:
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise ImportFailure("Use a public HTTPS URL without credentials", 422) from None
    return url


def _is_public(address: IPv4Address | IPv6Address) -> bool:
    if not address.is_global or address.is_multicast or address.is_reserved:
        return False
    if address.version == 6:
        return (
            address in IPV6_GLOBAL_UNICAST
            and address not in IPV6_PROTOCOL_ASSIGNMENTS
            and address not in IPV6_DOCUMENTATION
            and address.sixtofour is None
        )
    return address not in IPV4_PROTOCOL_ASSIGNMENTS and address not in IPV4_RELAY


async def _resolve(host: str, port: int) -> str:
    try:
        addresses = [ip_address(host)]
    except ValueError:
        results = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
        addresses = [ip_address(result[4][0]) for result in results]

    if not addresses or any(not _is_public(address) for address in addresses):
        raise ImportFailure("URL must resolve only to public addresses", 422)
    return str(addresses[0])


class ArticleParser(HTMLParser):
    ignored = {"title", "nav", "aside", "footer", "script", "style", "template", "noscript"}
    blocks = {"p", "br", "div", "li", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.sections: dict[str, list[tuple[str | None, bool]]] = {
            tag: [] for tag in ("article", "main", "body", "document")
        }
        self.depth = dict.fromkeys(self.sections, 0)
        self.depth["document"] = 1
        self.hidden = dict.fromkeys(self.ignored, 0)
        self.preformatted = False

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.hidden[tag] += 1
        elif not any(self.hidden.values()):
            if tag in self.depth:
                self.depth[tag] += 1
                self._append(None)
            elif tag in self.blocks:
                self._append(None)
                if tag == "pre":
                    self.preformatted = True

    def handle_endtag(self, tag):
        if tag in self.hidden and self.hidden[tag]:
            self.hidden[tag] -= 1
        elif not any(self.hidden.values()):
            if tag in self.depth and self.depth[tag]:
                self._append(None)
                self.depth[tag] -= 1
            elif tag in self.blocks:
                self._append(None)
                if tag == "pre":
                    self.preformatted = False

    def handle_data(self, data):
        if not any(self.hidden.values()):
            self._append(data)

    def _append(self, text: str | None) -> None:
        for tag, depth in self.depth.items():
            if depth:
                self.sections[tag].append((text, self.preformatted))

    def article_text(self) -> str:
        for fragments in self.sections.values():
            paragraphs = []
            parts = []
            preformatted = False
            for text, preserve in chain(fragments, [(None, False)]):
                if text is not None:
                    parts.append(text)
                    preformatted = preserve
                elif parts:
                    paragraph = "".join(parts)
                    if preformatted:
                        paragraph = paragraph.strip("\r\n")
                    else:
                        paragraph = " ".join(paragraph.split())
                    if paragraph.strip():
                        paragraphs.append(paragraph)
                    parts.clear()
            if paragraphs:
                return "\n\n".join(paragraphs)
        return ""


async def import_article(
    value: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> str:
    url = _parse_url(value)
    hostname = url.raw_host.decode("ascii")
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            address = await _resolve(hostname, url.port or 443)
            # Connect to the checked IP, while TLS and HTTP identify the original site.
            target = url.copy_with(host=address, fragment=None)
            async with httpx.AsyncClient(
                transport=transport, trust_env=False, follow_redirects=False
            ) as client:
                async with client.stream(
                    "GET", target,
                    headers={"Host": url.netloc.decode("ascii"), "Accept-Encoding": "identity"},
                    extensions={"sni_hostname": hostname.rstrip(".")},
                ) as response:
                    if response.status_code != 200:
                        raise ImportFailure("Could not fetch article text")
                    content_type = response.headers.get("content-type", "")
                    mime = content_type.partition(";")[0].strip().lower()
                    if mime not in TEXT_TYPES:
                        raise ImportFailure("Unsupported article content type")
                    content = Message()
                    content["content-type"] = content_type
                    charset = content.get_content_charset()
                    try:
                        encoding = codecs.lookup(charset if charset is not None else "utf-8-sig").name
                    except (LookupError, ValueError):
                        raise ImportFailure("Unsupported article character encoding") from None
                    if encoding not in TEXT_ENCODINGS:
                        raise ImportFailure("Unsupported article character encoding")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ImportFailure("Compressed article responses are unsupported")
                    length = response.headers.get("content-length", "")
                    if length.isascii() and length.isdecimal():
                        digits = length.lstrip("0") or "0"
                        if len(digits) > len(str(MAX_BYTES)) or int(digits) > MAX_BYTES:
                            raise ImportFailure("Article exceeds the size limit")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_BYTES:
                            raise ImportFailure("Article exceeds the size limit")
                        body.extend(chunk)
                    text = body.decode(encoding)
    except (TimeoutError, httpx.TimeoutException):
        raise ImportFailure("Article request timed out", 504) from None
    except (OSError, httpx.HTTPError, httpx.InvalidURL, UnicodeError):
        raise ImportFailure("Could not fetch article text") from None

    if mime == "text/html":
        parser = ArticleParser()
        try:
            parser.feed(text)
            parser.close()
        except (AssertionError, ValueError):
            raise ImportFailure("Article HTML could not be parsed") from None
        text = parser.article_text()
    if not text.strip():
        raise ImportFailure("Article contains no readable text")
    return text
