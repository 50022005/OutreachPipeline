from datetime import datetime, timezone
import hashlib
import json

import pytest

from core.orchestrator.config import PipelineError
from core.research.pages import PublicFetcher, extract_text, official, public_url


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/",
                                    "https://localhost/", "https://company.internal/", "file:///etc/passwd",
                                    "https://user:password@example.com/", "https://example.com:8443/",
                                    "https://www.linkedin.com/company/example", "https://example.com/login",
                                    "https://example.com/.env", "https://example.com/%2eenv.production", "https://example.com/.git/config",
                                    "https://example.com/?api_key=do-not-read"])
def test_unsafe_research_urls_are_rejected(url):
    with pytest.raises(PipelineError):
        public_url(url)


def test_official_domain_checks_do_not_accept_suffix_spoofing():
    assert official("https://www.example.com/contact", "https://example.com/")
    assert official("https://docs.example.com/", "https://example.com/")
    assert not official("https://example.com.attacker.test/", "https://example.com/")


def test_extracts_visible_text_and_public_mailto_without_scripts():
    text = extract_text('<p>Manual reports</p><script>fake@example.com</script><a href="mailto:hello@example.com">Email</a>')
    assert "hello@example.com" in text
    assert "fake@example.com" not in text


def test_robots_denial_stops_page_fetch_and_redirects_recheck_policy():
    calls = []
    def request(url):
        calls.append(url)
        if url == "https://example.com/robots.txt":
            return 200, {}, b"User-agent: *\nDisallow: /private\n"
        return 302, {"location": "/private"}, b""
    with pytest.raises(PipelineError, match="Robots"):
        PublicFetcher(request=request).fetch("https://example.com/start")
    assert calls == ["https://example.com/robots.txt", "https://example.com/start"]


def test_unsafe_redirect_rejected_before_request():
    calls = []
    def request(url):
        calls.append(url)
        if url.endswith("robots.txt"):
            return 404, {}, b""
        return 302, {"location": "http://127.0.0.1/secrets"}, b""
    with pytest.raises(PipelineError, match="Private"):
        PublicFetcher(request=request).fetch("https://example.com/")
    assert all("127.0.0.1" not in url for url in calls)


def test_cache_ttl_and_content_hash_avoid_refetch_and_detect_tampering(tmp_path):
    calls = []
    def request(url):
        calls.append(url)
        return (404, {}, b"") if url.endswith("robots.txt") else (200, {"content-type": "text/html"}, b"<p>Real public content</p>")
    fetcher = PublicFetcher(tmp_path, request=request)
    first = fetcher.fetch("https://example.com/")
    assert first["provenance"] == "public_fetch"
    assert fetcher.fetch("https://example.com/") == first
    assert len(calls) == 2
    path = next(tmp_path.glob("*.json"))
    stored = json.loads(path.read_text())
    stored["text"] = "Tampered data"
    path.write_text(json.dumps(stored))
    assert fetcher.fetch("https://example.com/")["text"] == "Real public content"
    assert len(calls) == 3


def test_no_cache_writes_in_preview_and_request_cap(tmp_path):
    def request(url):
        return (404, {}, b"") if url.endswith("robots.txt") else (200, {"content-type": "text/plain"}, b"Public content")
    fetcher = PublicFetcher(tmp_path / "not-created", request=request)
    fetcher.fetch("https://example.com/", write_cache=False)
    assert not (tmp_path / "not-created").exists()
    fetcher.calls = 40
    with pytest.raises(PipelineError, match="limit"):
        fetcher.fetch("https://example.com/other", write_cache=False)


def test_non_text_payload_and_excess_redirects_fail_closed():
    def binary(url):
        return (404, {}, b"") if url.endswith("robots.txt") else (200, {"content-type": "application/pdf"}, b"binary")
    with pytest.raises(PipelineError, match="HTML or plain text"):
        PublicFetcher(request=binary).fetch("https://example.com/")
    def loop(url):
        return (404, {}, b"") if url.endswith("robots.txt") else (302, {"location": "/again"}, b"")
    with pytest.raises(PipelineError, match="redirect limit"):
        PublicFetcher(request=loop).fetch("https://example.com/")
