#!/usr/bin/env python3
"""xpost — standalone x-post-reader CLI (FxEmbed / Syndication, stdlib only, Python 3.8+)."""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

UA = "curl/8.0"
V1 = "https://api.fxtwitter.com"
V2 = "https://api.fxtwitter.com/2"
SYND = "https://cdn.syndication.twimg.com/tweet-result"

TWEET_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,20})/status/(\d{10,25})",
    re.I,
)
BARE_ID_RE = re.compile(r"^\d{10,25}$")


def get_json(url: str, timeout: int = 25) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "*/*", "Connection": "close"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_ref(value: str) -> tuple[Optional[str], Optional[str]]:
    val = value.strip()
    m = TWEET_URL_RE.search(val)
    if m:
        return m.group(1), m.group(2)
    if BARE_ID_RE.match(val):
        return None, val
    return None, None


def v1_tweet(ref: str) -> tuple[str, dict[str, Any]]:
    handle, tid = parse_ref(ref)
    if not tid:
        raise SystemExit(f"error: could not parse tweet id from {ref!r}")
    urls = [
        ("fxtwitter", f"{V1}/{handle}/status/{tid}" if handle else f"{V1}/i/status/{tid}"),
        ("vxtwitter", f"https://api.vxtwitter.com/{handle}/status/{tid}" if handle else f"https://api.vxtwitter.com/i/status/{tid}"),
        ("syndication", f"{SYND}?id={tid}&lang=en&token=a"),
    ]
    errors = []
    for name, url in urls:
        try:
            d = get_json(url)
            if name == "syndication":
                if d.get("__typename") == "Tweet":
                    u = d.get("user") or {}
                    return name, {
                        "id": d.get("id_str"),
                        "url": f"https://x.com/{u.get('screen_name')}/status/{d.get('id_str')}",
                        "text": d.get("full_text") or d.get("text") or "",
                        "created_at": d.get("created_at"),
                        "likes": d.get("favorite_count"),
                        "retweets": d.get("retweet_count"),
                        "replies": d.get("conversation_count"),
                        "views": None,
                        "author": {
                            "name": u.get("name"),
                            "screen_name": u.get("screen_name"),
                            "followers": u.get("followers_count"),
                        },
                    }
            elif d.get("tweet"):
                return name, d["tweet"]
        except (urllib.error.URLError, urllib.error.HTTPError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
    raise SystemExit("error: all tweet sources failed:\n  " + "\n  ".join(errors))


def cmd_tweet(args: argparse.Namespace) -> None:
    source, t = v1_tweet(args.ref)
    if args.json:
        print(json.dumps(t, ensure_ascii=False, indent=2))
        return
    a = t.get("author") or {}
    print(f"### {a.get('name')} (@{a.get('screen_name')})")
    print(f"URL: {t.get('url')} (source: {source})")
    print(f"created: {t.get('created_at')}")
    print(
        f"likes={t.get('likes')} reposts={t.get('retweets')} "
        f"replies={t.get('replies')} views={t.get('views')}"
    )
    print()
    print((t.get("text") or "").strip())
    art = t.get("article") or {}
    blocks = (art.get("content") or {}).get("blocks") or []
    if blocks:
        print(f"\n--- X Article: {art.get('title', '')} ---")
        for b in blocks:
            if b.get("text"):
                print(b["text"])


def cmd_timeline(args: argparse.Namespace) -> None:
    h = args.handle.lstrip("@")
    q = urllib.parse.urlencode({"count": args.count, "with_replies": "1" if args.replies else "0"})
    d = get_json(f"{V2}/profile/{h}/statuses?{q}")
    res = d.get("results") or []
    print(f"@{h}: {len(res)} posts")
    for s in res:
        txt = " ".join(str(s.get("text") or "").split())
        print(
            f"  [{s.get('id')}] ({s.get('created_at')}) "
            f"likes={s.get('likes')} reposts={s.get('reposts')} replies={s.get('replies')}\n    {txt[:220]}"
        )


def main() -> None:
    p = argparse.ArgumentParser(prog="xpost", description="Read X/Twitter posts via FxEmbed.")
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("tweet", help="Read single post detail")
    t.add_argument("ref")
    t.add_argument("--json", action="store_true")
    t.set_defaults(fn=cmd_tweet)

    tl = sub.add_parser("timeline", help="Read user recent posts")
    tl.add_argument("handle")
    tl.add_argument("--count", type=int, default=20)
    tl.add_argument("--replies", action="store_true")
    tl.set_defaults(fn=cmd_timeline)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
