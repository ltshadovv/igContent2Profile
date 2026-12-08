#!/usr/bin/env python3
"""
Instagram owner resolver
========================

Given an Instagram post, reel, story-highlight or story URL, this tool returns the
owner's **username** and **full name**.

How it works
------------
Instagram server-side renders an Open Graph / Twitter-card block into the HTML of
every public post / reel / story / highlight page.  That metadata contains the
owner's display name and username, for example:

    <meta property="twitter:title" content="LOKA (@loka_music) • Instagram reel">
    <meta property="og:title"      content="Watch this story by <full name> on Instagram ...">
    <meta property="description"   content="See Instagram '...' highlights from Ashika_kitchen_vlog (@ashika_kitchen05)">

We fetch the page with `httpcloak` (Chrome TLS/HTTP2 fingerprint) and parse those
tags.  No login, API key or token is required — everything works logged-out.
Only when a page hides the full name do we fall back to the profile page.

The cookies below were captured from a real browser session.  They are optional
(Instagram serves the pages to anonymous clients too) but are included so the
session looks like the recorded browser.  `httpcloak` maintains the cookie jar, so
fresh `csrftoken` / `ig_did` values are picked up automatically on every response;
nothing expires the script.

Usage
-----
    python api_client.py <url> [<url> ...]
    python api_client.py            # runs the bundled examples

Examples
--------
    https://www.instagram.com/p/DcSwp32Ammz/?img_index=1
    https://www.instagram.com/reel/DXYgfwVAkjM/
    https://www.instagram.com/stories/highlights/17954793396252518/
    https://www.instagram.com/stories/hamdan__.sidd/3990500219133317857/
"""

from __future__ import annotations

import html as html_lib
import re
import sys
import time
from dataclasses import asdict, dataclass
from typing import Optional

# --- httpcloak is preferred; fall back to requests if it is unavailable --------
try:
    import httpcloak  # type: ignore
except Exception:  # pragma: no cover - graceful degradation
    httpcloak = None  # type: ignore

import requests  # noqa: E402  (used as httpcloak-compatible fallback / typing)


# =============================================================================
# Captured session data (safe to hardcode; public/logged-out endpoints)
# =============================================================================

# Cookies captured from the browser while solving the example URLs.
COOKIES = {
    "csrftoken": "-0qETCNG5XRUkp7_CKVxDL",
    "mid": "axgJ9AALAAFfb3xp0qzvD_7Ke2BO",
    "ig_did": "A697687F-FC73-4173-A69E-0D23AAF12FA5",
    "datr": "8QkYa2hm69xTYqKFFUnHHaZf",
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)

# httpcloak presets to try in order (all mimic a real Chrome build).
PRESETS = ["chrome-158-windows", "chrome-157-windows", "chrome-latest"]

BASE = "https://www.instagram.com"

# Zero-width / bidirectional marks Instagram sprinkles around display names.
_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"), None
)

# Instagram usernames: letters, digits, period, underscore (max 30 chars).
_USER_RE = r"[A-Za-z0-9._]{1,30}"


# =============================================================================
# Result model
# =============================================================================


@dataclass
class Owner:
    """Resolved owner information for an Instagram URL."""

    url: str
    kind: str  # "post" | "reel" | "tv" | "highlight" | "story" | "profile"
    username: Optional[str] = None
    full_name: Optional[str] = None
    user_id: Optional[str] = None

    def as_dict(self) -> dict:
        return asdict(self)


# =============================================================================
# HTTP session
# =============================================================================


class InstagramClient:
    """Thin wrapper around an httpcloak (or requests) session."""

    def __init__(self, preset: str = PRESETS[0], timeout: int = 30) -> None:
        self.timeout = timeout
        self._session = self._build_session(preset)

    def _build_session(self, preset: str):
        if httpcloak is not None:
            session = httpcloak.Session(
                preset=preset,
                timeout=self.timeout,
                retry=2,
                retry_on_status=[403, 429, 500, 502, 503],
            )
            for name, value in COOKIES.items():
                try:
                    session.set_cookie(
                        name, value, domain=".instagram.com", secure=True
                    )
                except Exception:
                    pass  # cookies are optional; never block a request on them
            return session

        # Fallback: plain requests with browser-like headers.
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "image/avif,image/webp,*/*;q=0.8"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        for name, value in COOKIES.items():
            session.cookies.set(name, value, domain=".instagram.com")
        return session

    def get_html(self, url: str, attempts: int = 3) -> str:
        """Fetch a page's HTML, retrying with alternate presets on failure."""
        last_err: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                resp = self._session.get(
                    url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
                if resp.status_code == 200 and resp.text:
                    return resp.text
                last_err = RuntimeError(
                    f"HTTP {resp.status_code} for {url}"
                )
            except Exception as exc:  # network / TLS failure
                last_err = exc
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
                if httpcloak is not None:
                    # Rotate to a fresh preset (and thus a fresh fingerprint).
                    self._session = self._build_session(
                        PRESETS[min(attempt + 1, len(PRESETS) - 1)]
                    )
        raise RuntimeError(f"Failed to fetch {url}: {last_err}")

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    # context-manager sugar
    def __enter__(self) -> "InstagramClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# =============================================================================
# Parsing helpers
# =============================================================================


def _meta(html: str, prop: str) -> Optional[str]:
    """Return the decoded content of a <meta property|name="prop"> tag."""
    patterns = (
        r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]+content=["\'](.*?)["\']',
        r'<meta[^>]+content=["\'](.*?)["\'][^>]+(?:property|name)=["\']%s["\']',
    )
    for pattern in patterns:
        match = re.search(pattern % re.escape(prop), html, re.S | re.I)
        if match:
            return html_lib.unescape(match.group(1))
    return None


def _clean_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    name = name.translate(_INVISIBLE)
    name = re.sub(r"\s+", " ", name).strip()
    return name or None


def _strip_at(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return value.lstrip("@").strip() or None


def _fullname_from_json(html: str, owner_id: Optional[str]) -> Optional[str]:
    """Best-effort fallback: walk the embedded SSR JSON for full_name/user id."""
    if not owner_id:
        return None
    for match in re.finditer(r'"id"\s*:\s*"%s"' % re.escape(owner_id), html):
        window = html[max(0, match.start() - 3000) : match.end() + 3000]
        fm = re.search(r'"full_name"\s*:\s*"([^"]*)"', window)
        if fm:
            return html_lib.unescape(fm.group(1))
    return None


def _owner_id_from_json(html: str, username: str) -> Optional[str]:
    m = re.search(
        r'"owner"\s*:\s*\{\s*"username"\s*:\s*"%s"\s*,\s*"id"\s*:\s*"(\d+)"'
        % re.escape(username),
        html,
    )
    return m.group(1) if m else None


# =============================================================================
# URL parsing
# =============================================================================


def parse_url(url: str) -> dict:
    """Classify an Instagram URL and extract its identifying parts."""
    url = url.strip()

    m = re.search(r"/stories/highlights/(\d+)", url, re.I)
    if m:
        return {"kind": "highlight", "highlight_id": m.group(1)}

    m = re.search(r"/stories/([^/?#]+)/(\d+)", url, re.I)
    if m:
        return {"kind": "story", "username": m.group(1), "story_id": m.group(2)}

    m = re.search(r"/(p|reel|reels|tv)/([A-Za-z0-9_-]+)", url, re.I)
    if m:
        kind = m.group(1).lower()
        if kind == "reels":
            kind = "reel"
        elif kind == "p":
            kind = "post"
        return {"kind": kind, "shortcode": m.group(2)}

    # A bare username or profile URL -> profile lookup.
    m = re.search(r"instagram\.com/([A-Za-z0-9._]+)/?$", url, re.I)
    if m:
        return {"kind": "profile", "username": m.group(1)}
    if re.fullmatch(_USER_RE, url.lstrip("@")):
        return {"kind": "profile", "username": url.lstrip("@")}

    raise ValueError(f"Unrecognised Instagram URL: {url!r}")


# =============================================================================
# Core resolvers
# =============================================================================


def _resolve_profile(client: InstagramClient, username: str) -> Owner:
    """Resolve a username to its display name via the profile page."""
    url = f"{BASE}/{username}/"
    html = client.get_html(url)
    og_title = _meta(html, "og:title") or _meta(html, "twitter:title") or ""

    full_name = None
    user = None
    m = re.search(
        r"^(.*?)\s*\(@(%s)\)\s*[•·]" % _USER_RE, og_title.strip(), re.S
    )
    if m:
        full_name = _clean_name(m.group(1))
        user = m.group(2)
    if not user:
        m = re.search(r"\(@(%s)\)" % _USER_RE, og_title)
        user = m.group(1) if m else username

    return Owner(
        url=url,
        kind="profile",
        username=user or username,
        full_name=full_name,
        user_id=_owner_id_from_json(html, user or username),
    )


def _resolve_post_or_reel(
    client: InstagramClient, kind: str, shortcode: str, original_url: str
) -> Owner:
    """Resolve a post / reel / tv page."""
    path_kind = "p" if kind == "post" else kind
    url = f"{BASE}/{path_kind}/{shortcode}/"
    html = client.get_html(url)

    username: Optional[str] = None
    full_name: Optional[str] = None

    # 1) twitter:title  ->  "Full Name (@username) • Instagram photos and videos"
    title = _meta(html, "twitter:title")
    if title:
        m = re.search(
            r"^(.*?)\s*\(@(%s)\)\s*[•·]" % _USER_RE, title.strip(), re.S
        )
        if m:
            full_name = _clean_name(m.group(1))
            username = m.group(2)

    # 2) og:url  ->  https://www.instagram.com/<username>/p/<shortcode>/
    if not username:
        og_url = _meta(html, "og:url") or ""
        m = re.search(r"instagram\.com/(%s)/(?:p|reel|reels|tv)/" % _USER_RE, og_url)
        if m:
            username = m.group(1)

    # 3) embedded JSON: "owner":{"username":..,"id":..}
    if not username:
        m = re.search(r'"owner"\s*:\s*\{\s*"username"\s*:\s*"(%s)"' % _USER_RE, html)
        if m:
            username = m.group(1)

    user_id = _owner_id_from_json(html, username) if username else None

    # 4) full name fallback from embedded JSON
    if not full_name and username:
        full_name = _clean_name(_fullname_from_json(html, user_id))

    # 5) last resort: profile page
    if username and not full_name:
        full_name = _resolve_profile(client, username).full_name

    return Owner(
        url=url,
        kind=kind,
        username=username,
        full_name=full_name,
        user_id=user_id,
    )


def _resolve_highlight(
    client: InstagramClient, highlight_id: str, original_url: str
) -> Owner:
    """Resolve a story-highlight page."""
    url = f"{BASE}/stories/highlights/{highlight_id}/"
    html = client.get_html(url)

    username: Optional[str] = None
    full_name: Optional[str] = None

    # description -> "See Instagram '<title>' highlights from Name (@username)"
    desc = _meta(html, "description") or ""
    m = re.search(
        r"highlights from\s+(.*?)\s*\(@(%s)\)" % _USER_RE, desc, re.S | re.I
    )
    if m:
        full_name = _clean_name(m.group(1))
        username = m.group(2)
    else:
        m = re.search(r"highlights from\s+@?(%s)" % _USER_RE, desc, re.I)
        if m:
            username = m.group(1)

    # og:title -> "... = @username"
    if not username:
        og_title = _meta(html, "og:title") or ""
        m = re.search(r"=\s*@?(%s)\s*$" % _USER_RE, og_title.strip())
        if m:
            username = m.group(1)

    # profile link in the page body: /<username>/
    if not username:
        m = re.search(r'href="/(' + _USER_RE + r')/"', html)
        if m:
            username = m.group(1)

    if username and not full_name:
        full_name = _resolve_profile(client, username).full_name

    return Owner(
        url=url,
        kind="highlight",
        username=username,
        full_name=full_name,
        user_id=_owner_id_from_json(html, username) if username else None,
    )


def _resolve_story(
    client: InstagramClient, username: str, story_id: str, original_url: str
) -> Owner:
    """Resolve a direct story page (username is already in the URL)."""
    url = f"{BASE}/stories/{username}/{story_id}/"
    html = client.get_html(url)

    full_name: Optional[str] = None
    og_title = _meta(html, "og:title") or ""

    # og:title -> "Watch this story by <Full Name> on Instagram before it disappears."
    m = re.search(r"story by\s+(.*?)\s+on Instagram", og_title, re.S | re.I)
    if m:
        candidate = _clean_name(m.group(1))
        # A trailing "(@username)" (occasionally present) is not part of the name.
        if candidate:
            candidate = re.sub(r"\s*\(@[^)]*\)\s*$", "", candidate).strip()
        full_name = candidate or None

    if not full_name:
        full_name = _resolve_profile(client, username).full_name

    return Owner(
        url=url,
        kind="story",
        username=username,
        full_name=full_name,
        user_id=_owner_id_from_json(html, username),
    )


def resolve_owner(url: str, client: Optional[InstagramClient] = None) -> Owner:
    """Public entry point: resolve the owner of any supported Instagram URL."""
    own_client = client is None
    client = client or InstagramClient()
    try:
        info = parse_url(url)
        kind = info["kind"]
        if kind == "highlight":
            return _resolve_highlight(client, info["highlight_id"], url)
        if kind == "story":
            return _resolve_story(client, info["username"], info["story_id"], url)
        if kind in ("post", "reel", "tv"):
            return _resolve_post_or_reel(client, kind, info["shortcode"], url)
        if kind == "profile":
            return _resolve_profile(client, info["username"])
        raise ValueError(f"Unsupported kind: {kind}")
    finally:
        if own_client:
            client.close()


# Backwards-friendly aliases for the individual capabilities.
def get_post_owner(url: str) -> Owner:
    """Resolve the owner of a post URL."""
    return resolve_owner(url)


def get_reel_owner(url: str) -> Owner:
    """Resolve the owner of a reel URL."""
    return resolve_owner(url)


def get_highlight_owner(url: str) -> Owner:
    """Resolve the owner of a story-highlight URL."""
    return resolve_owner(url)


def get_story_owner(url: str) -> Owner:
    """Resolve the owner of a story URL."""
    return resolve_owner(url)


def get_profile(username: str, client: Optional[InstagramClient] = None) -> Owner:
    """Resolve a username (with or without leading @) to username + full name."""
    own_client = client is None
    client = client or InstagramClient()
    try:
        return _resolve_profile(client, username.lstrip("@"))
    finally:
        if own_client:
            client.close()


# =============================================================================
# CLI
# =============================================================================

# DEMO_URLS = [
#     "https://www.instagram.com/p/DcSwp32Ammz/?img_index=1",
#     "https://www.instagram.com/reels/Dckod5zMo4Z/",
#     "https://www.instagram.com/stories/highlights/17954793396252518/",
#     "https://www.instagram.com/stories/hamdan__.sidd/3990500219133317857/",
# ]
DEMO_URLS = [
    "https://www.instagram.com/reels/Dckod5zMo4Z/",
]

def _print_owner(owner: Owner) -> None:
    print(f"URL        : {owner.url}")
    print(f"Type       : {owner.kind}")
    print(f"Username   : {owner.username}")
    print(f"Full name  : {owner.full_name}")
    if owner.user_id:
        print(f"User ID    : {owner.user_id}")
    print("-" * 60)


def main(argv: list[str]) -> int:
    urls = argv[1:] or DEMO_URLS
    exit_code = 0
    # One shared client -> connection reuse + shared cookie jar across lookups.
    with InstagramClient() as client:
        for url in urls:
            try:
                _print_owner(resolve_owner(url, client=client))
            except Exception as exc:
                exit_code = 1
                print(f"URL        : {url}")
                print(f"ERROR      : {exc}")
                print("-" * 60)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
