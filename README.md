# Instagram Owner Resolver

Given an Instagram **post**, **reel**, **story‑highlight**, or **story** URL, this
tool returns the **username** and **full name** of the account that owns it.

It works fully **logged‑out** — no login, API key, or token required.

---

## Quick start

```bash
pip install httpcloak requests     # httpcloak provides the browser fingerprint
python api_client.py               # runs the bundled example URLs
```

Pass any URLs you want:

```bash
python api_client.py \
  "https://www.instagram.com/p/DcSwp32Ammz/?img_index=1" \
  "https://www.instagram.com/reel/DXYgfwVAkjM/" \
  "https://www.instagram.com/stories/highlights/17954793396252518/" \
  "https://www.instagram.com/stories/hamdan__.sidd/3990500219133317857/"
```

Example output:

```
URL        : https://www.instagram.com/p/DcSwp32Ammz/
Type       : post
Username   : loka_music
Full name  : LOKA
------------------------------------------------------------
URL        : https://www.instagram.com/stories/highlights/17954793396252518/
Type       : highlight
Username   : ashika_kitchen05
Full name  : Ashika_kitchen_vlog
------------------------------------------------------------
```

## Library usage

```python
from api_client import resolve_owner, get_profile

# Any supported URL (post / reel / highlight / story / profile)
owner = resolve_owner("https://www.instagram.com/reel/DXYgfwVAkjM/")
print(owner.username)   # "loka_music"
print(owner.full_name)  # "LOKA"

# Convenience wrappers exist too:
# get_post_owner(url), get_reel_owner(url),
# get_highlight_owner(url), get_story_owner(url)

# Look up a profile directly (leading @ optional)
p = get_profile("@ashika_kitchen05")
print(p.full_name)      # "Ashika_kitchen_vlog"
```

Reuse one client across many lookups for connection + cookie reuse:

```python
from api_client import InstagramClient, resolve_owner

with InstagramClient() as client:
    for url in urls:
        owner = resolve_owner(url, client=client)
        print(owner.as_dict())
```

`Owner` fields: `url`, `kind`, `username`, `full_name`, `user_id` (when available).

---

## API / endpoints discovered

| Purpose | Request | Auth |
|---|---|---|
| Post / reel page | `GET https://www.instagram.com/{p\|reel}/{shortcode}/` | none (public HTML) |
| Story highlight | `GET https://www.instagram.com/stories/highlights/{highlight_id}/` | none (public HTML) |
| Story | `GET https://www.instagram.com/stories/{username}/{story_id}/` | none (public HTML) |
| Profile (fallback) | `GET https://www.instagram.com/{username}/` | none (public HTML) |

Instagram server‑side renders the owner data into Open Graph / Twitter‑card
`<meta>` tags. The parser reads those tags:

* **Post / reel** → `twitter:title` = `"LOKA (@loka_music) • Instagram ..."`
* **Highlight** → `description` = `"... highlights from Ashika_kitchen_vlog (@ashika_kitchen05)"`
* **Story** → `og:title` = `"Watch this story by ہمدان صدیقی on Instagram ..."`
* **Profile** → `og:title` = `"LOKA (@loka_music) • Instagram photos and videos"`

`og:url` is also used to recover the username for posts/reels, and the embedded
server‑side JSON (`"owner":{"username":..,"id":..}`, `"full_name":..`) is used as a
secondary fallback.

## How requests are made

* Uses **`httpcloak`** (`chrome-158-windows` preset) so the TLS / HTTP‑2 / header
  fingerprint matches a real Chrome build, with `retry` on 403/429/5xx. It falls
  back to `requests` automatically if `httpcloak` is not installed.
* On failure the client rotates through Chrome presets and retries.

## Authentication & freshness

* **No authentication is needed** — every endpoint is public and works logged out.
* The session is preloaded with the cookies captured from the recorded browser
  session (`csrftoken`, `mid`, `ig_did`, `datr`), but they are **optional**.
* `httpcloak` keeps a live cookie jar, so a refreshed `csrftoken` / `ig_did` from
  every response is stored automatically. There is no token/refresh flow to go
  stale, so no re‑authentication logic is required.

## Caveats

* **Private accounts / login‑walled pages**: if Instagram hides a page behind a
  login wall for anonymous clients, the owner can't be read. Post, reel, highlight
  and story pages for public accounts work; some content may still require login.
* **Rate limiting**: Instagram can throttle repeated anonymous requests. The
  client retries with backoff and alternate presets, but heavy use may still be
  temporarily blocked.
* **Full name can equal the username** or be empty if the account never set a
  display name; in that case `full_name` is whatever the page exposes (or `None`).
* **Bare‑token inputs**: a value like `DcSwp32Ammz` is ambiguous between a
  shortcode and a username and is treated as a **profile**; pass a full URL to
  disambiguate.
* Story pages expose the username in the URL; the display name comes from the
  page metadata (or the profile page fallback).

---

## Files

* `api_client.py` — the client (CLI + library).
* `README.md` — this document.
