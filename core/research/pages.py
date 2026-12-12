from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
from pathlib import Path
import socket
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit, unquote
from urllib.robotparser import RobotFileParser

from core.orchestrator.config import PipelineError


USER_AGENT = "StellaPipelineResearch/0.2"
MAX_BYTES = 1_000_000


def clean(text):
    return " ".join(text.split())


def public_url(value):
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except (ValueError, TypeError) as exc:
        raise PipelineError("Invalid public URL") from exc
    if (parts.scheme not in {"http", "https"} or not host or parts.username or parts.password
            or port not in (None, 80 if parts.scheme == "http" else 443)):
        raise PipelineError("Only public HTTP(S) URLs on standard ports are allowed")
    if host.lower() in {"localhost", "metadata.google.internal"} or host.lower().endswith((".localhost", ".local", ".internal")):
        raise PipelineError("Private hostnames are not research sources")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise PipelineError("Private IP addresses are not research sources")
    if any(segment.lower() in {"login", "signin", "sign-in", "account", "admin", "auth", ".git", ".aws", ".ssh"}
           or segment.lower().startswith(".env")
           for segment in unquote(parts.path).split("/")) or host.lower().endswith("linkedin.com"):
        raise PipelineError("Login-gated, credential paths, and LinkedIn are excluded")
    if any(any(word in key.lower() for word in ("token", "secret", "password", "api_key", "apikey")) for key in parse_qs(parts.query)):
        raise PipelineError("Credential-bearing URLs are excluded")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def domain(value):
    return urlsplit(public_url(value)).hostname.lower().removeprefix("www.")


def official(url, website):
    host, company = domain(url), domain(website)
    return host == company or host.endswith("." + company)


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden += 1
        if not self.hidden and tag == "a":
            href = dict(attrs).get("href", "")
            if href.lower().startswith("mailto:"):
                self.parts.append(unquote(href[7:].split("?", 1)[0]))

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def extract_text(body, content_type="text/html"):
    if "html" not in content_type:
        return clean(body)
    parser = PageText()
    parser.feed(body)
    return clean(" ".join(parser.parts))


def _get(url):
    # Resolve/validate before connection, then pin the actual socket to a validated
    # address. HTTPS still verifies the original hostname/certificate.
    url = public_url(url)
    parts = urlsplit(url)
    port = 443 if parts.scheme == "https" else 80
    try:
        addresses = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PipelineError("Research hostname resolution failed") from exc
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise PipelineError("Research hostname resolves to a private address")
    address = addresses[0][4][0]
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parts.hostname, port, timeout=10)
    connection._create_connection = lambda endpoint, timeout, source_address=None: socket.create_connection((address, port), timeout, source_address)
    try:
        connection.request("GET", urlunsplit(("", "", parts.path, parts.query, "")),
                           headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise PipelineError("Research page exceeds 1 MB limit")
        return response.status, dict((k.lower(), v) for k, v in response.getheaders()), body
    except (OSError, http.client.HTTPException) as exc:
        raise PipelineError("Public page request failed") from exc
    finally:
        connection.close()


class PublicFetcher:
    def __init__(self, cache=None, *, ttl_hours=24, request=None):
        self.cache = Path(cache) if cache else None
        self.ttl = timedelta(hours=ttl_hours)
        self.request = request or _get
        self.calls = 0
        self.robots = {}

    def _request(self, url):
        if self.calls >= 40:
            raise PipelineError("Research request limit of 40 reached")
        self.calls += 1
        return self.request(url)

    def _allowed(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            status, headers, body = self._request(origin + "/robots.txt")
            if status == 404:
                self.robots[origin] = True
            elif status == 200:
                robots = RobotFileParser()
                robots.parse(body.decode("utf-8", "replace").splitlines())
                self.robots[origin] = robots
            else:
                self.robots[origin] = False
        policy = self.robots[origin]
        return policy if isinstance(policy, bool) else policy.can_fetch(USER_AGENT, url)

    def fetch(self, url, *, write_cache=True):
        original = url = public_url(url)
        key = hashlib.sha256(url.encode()).hexdigest()
        cached = self.cache / f"{key}.json" if self.cache else None
        now = datetime.now(timezone.utc)
        if cached and cached.is_file():
            try:
                entry = json.loads(cached.read_text(encoding="utf-8"))
                age = now - datetime.fromisoformat(entry["captured_at"])
                if (entry["url"] == original and timedelta(0) <= age < self.ttl
                        and entry["content_hash"] == hashlib.sha256(entry["text"].encode()).hexdigest()):
                    return entry
            except (ValueError, KeyError, TypeError):
                pass
        for attempt in range(4):
            if not self._allowed(url):
                raise PipelineError("Robots policy denies research or could not be verified")
            status, headers, body = self._request(url)
            if status in {301, 302, 303, 307, 308} and headers.get("location"):
                url = public_url(urljoin(url, headers["location"]))
                continue
            if status != 200:
                raise PipelineError(f"Public page returned HTTP {status}")
            content_type = headers.get("content-type", "")
            if not any(t in content_type.lower() for t in ("text/html", "text/plain", "application/xhtml+xml")):
                raise PipelineError("Research sources must be HTML or plain text")
            text = extract_text(body.decode("utf-8", "replace"), content_type)
            if not text:
                raise PipelineError("Public page has no usable text")
            entry = {"url": original, "final_url": url, "text": text,
                     "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                     "captured_at": now.isoformat(), "provenance": "public_fetch"}
            if cached and write_cache:
                cached.parent.mkdir(parents=True, exist_ok=True)
                temporary = cached.with_suffix(".tmp")
                temporary.write_text(json.dumps(entry), encoding="utf-8")
                temporary.replace(cached)
            return entry
        raise PipelineError("Research redirect limit reached")
