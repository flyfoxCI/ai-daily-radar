from __future__ import annotations

import concurrent.futures
import email.utils
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+")
X_STATUS_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,20})/status/(\d{10,25})",
    re.I,
)
HARDCORE_LINK_DOMAINS = (
    "github.com",
    "arxiv.org",
    "huggingface.co",
    "openai.com",
    "anthropic.com",
    "deepmind.google",
    "blog.google",
    "ai.meta.com",
    "nvidia.com",
    "blogs.nvidia.com",
    "mistral.ai",
    "x.ai",
    "qwenlm.github.io",
    "deepseek.com",
)


def parse_twitter_time(val: Any) -> Optional[datetime]:
    if not val:
        return None
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_external_urls(text: str, raw_obj: Optional[dict[str, Any]] = None) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        cleaned = u.rstrip(".,;:!?。，；：")
        parsed = urllib.parse.urlsplit(cleaned)
        host = (parsed.hostname or "").lower()
        if not host or host in ("x.com", "twitter.com", "www.x.com", "www.twitter.com", "t.co", "pic.twitter.com"):
            return
        if cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)

    if isinstance(raw_obj, dict):
        raw_text_facets = ((raw_obj.get("raw_text") or {}).get("facets")) or []
        for f in raw_text_facets:
            rep = f.get("replacement") or f.get("display") or ""
            if isinstance(rep, str) and rep.startswith("http"):
                _add(rep)
        entities = raw_obj.get("entities") or {}
        for uo in entities.get("urls") or []:
            exp = uo.get("expanded_url") or uo.get("url") or ""
            if exp:
                _add(exp)

    for m in URL_RE.findall(text or ""):
        _add(m)
    return urls


def _has_hardcore_link(urls: list[str]) -> bool:
    for u in urls:
        host = (urllib.parse.urlsplit(u).hostname or "").lower()
        for dom in HARDCORE_LINK_DOMAINS:
            if host == dom or host.endswith("." + dom):
                return True
    return False


def _article_to_text(article: Optional[dict[str, Any]]) -> str:
    if not isinstance(article, dict):
        return ""
    title = str(article.get("title") or "").strip()
    blocks = (article.get("content") or {}).get("blocks") or []
    parts = [f"[X长文] {title}"] if title else []
    for b in blocks:
        t = str(b.get("text") or "").strip()
        if t:
            parts.append(t)
    joined = "\n".join(parts)
    return joined[:2500]


def _safe_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


class XPostReader:
    """Zero-key X/Twitter reader backed by FxEmbed (api.fxtwitter.com) + Syndication."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.v1_base = str(cfg.get("fxtwitter_v1_base") or "https://api.fxtwitter.com").rstrip("/")
        self.v2_base = str(cfg.get("fxtwitter_v2_base") or "https://api.fxtwitter.com/2").rstrip("/")
        self.syndication_url = str(cfg.get("syndication_url") or "https://cdn.syndication.twimg.com/tweet-result")
        self.per_user_count = int(cfg.get("per_user_count") or 20)
        self.concurrency = int(cfg.get("concurrency") or 6)
        self.timeout = int(cfg.get("timeout_seconds") or 20)
        self.hydrate_top = int(cfg.get("hydrate_top_candidates") or 40)
        self.spillover_min_quotes = int(cfg.get("spillover_min_quotes") or 2)

    def _get_json(self, url: str) -> Any:
        last_exc: Optional[Exception] = None
        for attempt in range(3):
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "curl/8.0",
                    "Accept": "*/*",
                    "Connection": "close",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise
        raise last_exc or RuntimeError("Request failed")

    def fetch_user_timeline(self, handle: str, count: Optional[int] = None) -> list[dict[str, Any]]:
        clean = handle.lstrip("@")
        q = urllib.parse.urlencode({"count": count or self.per_user_count, "with_replies": "0"})
        url = f"{self.v2_base}/profile/{urllib.parse.quote(clean)}/statuses?{q}"
        data = self._get_json(url)
        return data.get("results") or []

    def fetch_single_post(self, handle: Optional[str], tweet_id: str) -> Optional[dict[str, Any]]:
        tid = str(tweet_id).strip()
        if not tid or not tid.isdigit():
            return None
        clean = handle.lstrip("@") if handle else None
        endpoints = [
            ("fxtwitter", f"{self.v1_base}/{clean}/status/{tid}" if clean else f"{self.v1_base}/i/status/{tid}"),
            ("vxtwitter", f"https://api.vxtwitter.com/{clean}/status/{tid}" if clean else f"https://api.vxtwitter.com/i/status/{tid}"),
            ("syndication", f"{self.syndication_url}?id={tid}&lang=en&token=a"),
        ]
        for source_name, url in endpoints:
            try:
                data = self._get_json(url)
            except Exception:
                continue
            if source_name == "syndication":
                if data.get("__typename") != "Tweet":
                    continue
                u = data.get("user") or {}
                author = str(u.get("screen_name") or clean or "")
                text = str(data.get("full_text") or data.get("text") or "").strip()
                dt = parse_twitter_time(data.get("created_at"))
                return {
                    "id": str(data.get("id_str") or tid),
                    "author": author,
                    "author_name": str(u.get("name") or author),
                    "author_followers": _safe_int(u.get("followers_count")),
                    "created_at_dt": dt,
                    "created_at_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else "",
                    "text": text,
                    "is_article": False,
                    "metrics": {
                        "likes": _safe_int(data.get("favorite_count")) or 0,
                        "reposts": _safe_int(data.get("retweet_count")) or 0,
                        "replies": _safe_int(data.get("conversation_count")) or 0,
                        "views": None,
                    },
                    "url": f"https://x.com/{author}/status/{tid}" if author else f"https://x.com/i/status/{tid}",
                    "quote": None,
                    "external_urls": _extract_external_urls(text, data),
                    "hydrated_source": source_name,
                }
            tw = data.get("tweet")
            if not isinstance(tw, dict):
                continue
            a = tw.get("author") or {}
            author = str(a.get("screen_name") or clean or "")
            raw_text = str(tw.get("text") or "").strip()
            art_text = _article_to_text(tw.get("article"))
            full_text = f"{art_text}\n{raw_text}".strip() if art_text else raw_text
            dt = parse_twitter_time(tw.get("created_at") or tw.get("created_timestamp"))
            q_obj = None
            if isinstance(tw.get("quote"), dict):
                q = tw["quote"]
                qa = q.get("author") or {}
                q_author = str(qa.get("screen_name") or "")
                q_id = str(q.get("id") or "")
                q_obj = {
                    "id": q_id,
                    "author": q_author,
                    "author_name": str(qa.get("name") or q_author),
                    "text": str(q.get("text") or "").strip()[:800],
                    "url": str(q.get("url") or (f"https://x.com/{q_author}/status/{q_id}" if q_author and q_id else "")),
                }
            return {
                "id": str(tw.get("id") or tid),
                "author": author,
                "author_name": str(a.get("name") or author),
                "author_followers": _safe_int(a.get("followers")),
                "created_at_dt": dt,
                "created_at_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else "",
                "text": full_text,
                "is_article": bool(art_text),
                "metrics": {
                    "likes": _safe_int(tw.get("likes")) or 0,
                    "reposts": _safe_int(tw.get("retweets")) or 0,
                    "replies": _safe_int(tw.get("replies")) or 0,
                    "views": _safe_int(tw.get("views")),
                },
                "url": f"https://x.com/{author}/status/{tid}" if author else str(tw.get("url") or ""),
                "quote": q_obj,
                "external_urls": _extract_external_urls(full_text, tw),
                "hydrated_source": source_name,
            }
        return None

    def collect_pool_24h(
        self,
        handles: list[str],
        window_start: datetime,
        window_end: datetime,
        recent_boost_hours: int = 6,
    ) -> dict[str, Any]:
        handles_lower = {h.lstrip("@").lower() for h in handles}
        recent_cutoff = window_end - timedelta(hours=recent_boost_hours)

        posts_by_id: dict[str, dict[str, Any]] = {}
        # external_tweet_id -> {"author": str, "quoters": set[str]}
        spillover_refs: dict[str, dict[str, Any]] = {}
        ok_handles = 0
        failed_handles: list[str] = []
        active_authors: set[str] = set()
        raw_total_in_window = 0
        skipped_retweets = 0

        def _fetch_one(h: str) -> tuple[str, Optional[list[dict[str, Any]]], Optional[str]]:
            try:
                return h, self.fetch_user_timeline(h), None
            except Exception as exc:
                return h, None, str(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futs = [pool.submit(_fetch_one, h) for h in handles]
            for fut in concurrent.futures.as_completed(futs):
                h, statuses, err = fut.result()
                if err is not None or statuses is None:
                    failed_handles.append(h)
                    continue
                ok_handles += 1
                for s in statuses:
                    dt = parse_twitter_time(s.get("created_at") or s.get("created_timestamp"))
                    if dt is None or dt < window_start or dt > window_end:
                        continue
                    text = str(s.get("text") or "").strip()
                    author_obj = s.get("author") or {}
                    author = str(author_obj.get("screen_name") or h).lstrip("@")
                    author_name = str(author_obj.get("name") or author)
                    tid = str(s.get("id") or "").strip()
                    if not tid:
                        continue

                    # Track retweets or quote references for List spillover
                    # On FxEmbed v2 timeline, retweets often appear as the original tweet with author != queried handle
                    rt_obj = s.get("reposted_status") or s.get("retweeted_status")
                    is_foreign_rt = bool(author) and (author.lower() != h.lstrip("@").lower())
                    is_rt = bool(rt_obj) or text.startswith("RT @") or is_foreign_rt
                    if is_rt:
                        skipped_retweets += 1
                        if isinstance(rt_obj, dict):
                            rt_id = str(rt_obj.get("id") or "")
                            rt_a = str(((rt_obj.get("author") or {}).get("screen_name")) or "").lstrip("@")
                            if rt_id and rt_a and rt_a.lower() not in handles_lower:
                                entry = spillover_refs.setdefault(rt_id, {"author": rt_a, "quoters": set()})
                                entry["quoters"].add(h.lstrip("@"))
                        elif is_foreign_rt and author.lower() not in handles_lower:
                            entry = spillover_refs.setdefault(tid, {"author": author, "quoters": set()})
                            entry["quoters"].add(h.lstrip("@"))
                        continue

                    # Check quote object or embedded x.com status link for spillover
                    q_obj = s.get("quote") or s.get("quoted_status")
                    if isinstance(q_obj, dict):
                        q_id = str(q_obj.get("id") or "")
                        q_a = str(((q_obj.get("author") or {}).get("screen_name")) or "").lstrip("@")
                        if q_id and q_a and q_a.lower() not in handles_lower:
                            entry = spillover_refs.setdefault(q_id, {"author": q_a, "quoters": set()})
                            entry["quoters"].add(author)
                    else:
                        for q_a, q_id in X_STATUS_RE.findall(text):
                            if q_id != tid and q_a.lower() not in handles_lower:
                                entry = spillover_refs.setdefault(q_id, {"author": q_a, "quoters": set()})
                                entry["quoters"].add(author)

                    raw_total_in_window += 1
                    active_authors.add(author.lower())
                    ext_urls = _extract_external_urls(text, s)
                    likes = _safe_int(s.get("likes")) or 0
                    reposts = _safe_int(s.get("reposts") if s.get("reposts") is not None else s.get("retweets")) or 0
                    replies = _safe_int(s.get("replies")) or 0
                    views = _safe_int(s.get("views"))

                    posts_by_id[tid] = {
                        "id": tid,
                        "author": author,
                        "author_name": author_name,
                        "author_followers": _safe_int(author_obj.get("followers")),
                        "created_at_dt": dt,
                        "created_at_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "text": text,
                        "is_article": "x.com/i/article/" in text,
                        "metrics": {
                            "likes": likes,
                            "reposts": reposts,
                            "replies": replies,
                            "views": views,
                        },
                        "url": f"https://x.com/{author}/status/{tid}",
                        "quote": None,
                        "external_urls": ext_urls,
                        "source_label": "List 精选",
                        "breakout_origin": None,
                        "is_recent_boost": dt >= recent_cutoff,
                        "has_hardcore_link": _has_hardcore_link(ext_urls),
                        "verified_link": False,
                        "verified_note": "",
                        "smart_followers_note": "",
                    }

        # Hydrate top List candidates via v1 endpoint (gets views, X Article full text, quote details)
        def _priority(p: dict[str, Any]) -> float:
            m = p["metrics"]
            base = float(m["likes"] + m["reposts"] * 2 + m["replies"])
            if p["has_hardcore_link"]:
                base += 80.0
            if p["is_recent_boost"]:
                base += 40.0
            if p["is_article"]:
                base += 100.0
            return base

        ranked_list = sorted(posts_by_id.values(), key=_priority, reverse=True)
        to_hydrate = ranked_list[: self.hydrate_top]

        def _hydrate_post(p: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
            return p["id"], self.fetch_single_post(p["author"], p["id"])

        hydrated_ok = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            for tid, detail in pool.map(_hydrate_post, to_hydrate):
                if not detail:
                    continue
                hydrated_ok += 1
                p = posts_by_id[tid]
                if detail.get("text"):
                    p["text"] = detail["text"]
                p["is_article"] = bool(detail.get("is_article"))
                p["quote"] = detail.get("quote")
                if detail.get("author_name"):
                    p["author_name"] = detail["author_name"]
                if detail.get("author_followers") is not None:
                    p["author_followers"] = detail["author_followers"]
                dm = detail.get("metrics") or {}
                for k in ("likes", "reposts", "replies", "views"):
                    if dm.get(k) is not None:
                        p["metrics"][k] = dm[k]
                if detail.get("external_urls"):
                    merged_urls = list(dict.fromkeys(p["external_urls"] + detail["external_urls"]))
                    p["external_urls"] = merged_urls
                    p["has_hardcore_link"] = _has_hardcore_link(merged_urls)
                if detail.get("quote") and detail["quote"].get("id"):
                    q = detail["quote"]
                    q_id = str(q["id"])
                    q_a = str(q.get("author") or "").lstrip("@")
                    if q_id and q_a and q_a.lower() not in handles_lower:
                        entry = spillover_refs.setdefault(q_id, {"author": q_a, "quoters": set()})
                        entry["quoters"].add(p["author"])

        # Collect List spillover breakout posts (>= spillover_min_quotes distinct pool members)
        spillover_posts: list[dict[str, Any]] = []
        spillover_candidates = [
            (tid, info)
            for tid, info in spillover_refs.items()
            if len(info["quoters"]) >= self.spillover_min_quotes and tid not in posts_by_id
        ]
        for tid, info in spillover_candidates[:10]:
            detail = self.fetch_single_post(info["author"], tid)
            if not detail or not detail.get("created_at_dt"):
                continue
            dt = detail["created_at_dt"]
            if dt < window_start or dt > window_end:
                continue
            quoters_str = "、".join("@" + q for q in sorted(info["quoters"]))
            detail["source_label"] = "破圈上升"
            detail["breakout_origin"] = f"List外溢（被 {quoters_str} 引用/转发）"
            detail["is_recent_boost"] = dt >= recent_cutoff
            detail["has_hardcore_link"] = _has_hardcore_link(detail.get("external_urls") or [])
            detail["verified_link"] = False
            detail["verified_note"] = ""
            detail["smart_followers_note"] = ""
            spillover_posts.append(detail)

        recent_6h_count = sum(1 for p in posts_by_id.values() if p["is_recent_boost"])
        hardcore_link_count = sum(1 for p in posts_by_id.values() if p["has_hardcore_link"])

        coverage_note = (
            f"x-post-reader（FxEmbed）并发扫描 {len(handles)} 位精选池账号，成功 {ok_handles} 位"
            + (f"（失败 {len(failed_handles)} 位）" if failed_handles else "（无失败）")
            + f"；24h 窗口内共抓到 {len(posts_by_id)} 条唯一原帖（{len(active_authors)} 位活跃作者，已过滤 {skipped_retweets} 条纯转推），"
            + f"其中近 {recent_boost_hours}h 新帖 {recent_6h_count} 条、含 GitHub/arXiv/官方外链帖 {hardcore_link_count} 条；"
            + f"Top {hydrated_ok} 候选已通过单帖接口补齐浏览量与长文正文；List 外溢捕获 {len(spillover_posts)} 条。"
        )

        return {
            "list_posts": list(posts_by_id.values()),
            "spillover_posts": spillover_posts,
            "coverage_note": coverage_note,
            "stats": {
                "handles_total": len(handles),
                "handles_ok": ok_handles,
                "handles_failed": len(failed_handles),
                "unique_posts": len(posts_by_id),
                "active_authors": len(active_authors),
                "recent_boost_count": recent_6h_count,
                "hardcore_link_count": hardcore_link_count,
                "spillover_count": len(spillover_posts),
            },
        }
