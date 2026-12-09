from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from typing import Any, Optional

TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
GITHUB_REPO_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/|$)")
PRIORITY_DOMAINS = (
    "github.com",
    "arxiv.org",
    "huggingface.co",
    "anthropic.com",
    "openai.com",
    "deepmind.google",
    "blog.google",
    "ai.meta.com",
    "nvidia.com",
    "blogs.nvidia.com",
)


def _domain_priority(url: str) -> int:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    for idx, dom in enumerate(PRIORITY_DOMAINS):
        if host == dom or host.endswith("." + dom):
            return idx
    return 100


def _try_github_repo_api(url: str, timeout: int = 10) -> Optional[str]:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if host != "github.com":
        return None
    m = GITHUB_REPO_RE.match(parsed.path or "")
    if not m or m.group(1).lower() in ("topics", "explore", "orgs", "features", "settings"):
        return None
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    try:
        req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": "ai-daily-radar/1.0",
                "Accept": "application/vnd.github+json",
                "Connection": "close",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            info = json.loads(resp.read().decode("utf-8", "replace"))
            stars = info.get("stargazers_count")
            desc = str(info.get("description") or "").strip()
            parts = [f"GitHub {owner}/{repo}"]
            if stars is not None:
                parts.append(f"★{stars}")
            if desc:
                parts.append(desc[:80])
            return " · ".join(parts)
    except Exception:
        return None


def _fetch_http_title(url: str, timeout: int = 10) -> Optional[str]:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; AIDailyRadar/1.0)",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Connection": "close",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        chunk = resp.read(32768).decode("utf-8", "ignore")
    m = TITLE_RE.search(chunk)
    if m:
        title = " ".join(html.unescape(m.group(1)).split())
        if title:
            return f"{host}：{title[:90]}"
    return f"{host}（HTTP 200 可访问）"


def _fetch_via_tinyfish(url: str, api_key: str, base_url: str, timeout: int = 60) -> Optional[str]:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    endpoint = base_url.rstrip("/") + "/v1/automation/run"
    payload = {
        "url": url,
        "goal": (
            "Read this page and extract its title and one concise factual sentence "
            "(such as version, release date, benchmark metric, or pricing). "
            'Return JSON with keys "title" and "fact".'
        ),
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "X-API-Key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ai-daily-radar/1.0",
            "Connection": "close",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))

    status = str(data.get("status") or "").upper()
    result = data.get("result")
    if status == "FAILED" or (status and status != "COMPLETED" and not result):
        return None

    summary_parts: list[str] = []
    if isinstance(result, dict):
        t = str(result.get("title") or "").strip()
        f = str(result.get("fact") or result.get("summary") or "").strip()
        if t:
            summary_parts.append(t)
        if f and f != t:
            summary_parts.append(f)
        if not summary_parts:
            summary_parts.append(json.dumps(result, ensure_ascii=False))
    elif isinstance(result, list) and result:
        summary_parts.append(json.dumps(result[0], ensure_ascii=False))
    elif isinstance(result, str) and result.strip():
        summary_parts.append(result.strip())

    cleaned = " ".join(" — ".join(summary_parts).split()).strip()
    if not cleaned:
        return None
    return f"{host}（TinyFish）：{cleaned[:110]}"


def verify_candidate_links(candidates: list[dict[str, Any]], cfg: dict[str, Any]) -> str:
    if not cfg.get("enabled", True):
        return "外链一跳核验已在配置中关闭。"
    max_checks = int(cfg.get("max_link_checks") or 8)
    timeout = int(cfg.get("timeout_seconds") or 10)
    tinyfish_key = str(cfg.get("tinyfish_api_key") or "").strip()
    tinyfish_base = str(cfg.get("tinyfish_base_url") or "https://agent.tinyfish.ai").strip()
    tinyfish_max = int(cfg.get("tinyfish_max_checks") or 3)
    tinyfish_timeout = int(cfg.get("tinyfish_timeout_seconds") or 60)

    if max_checks <= 0:
        return "外链一跳核验上限为 0，未执行。"

    checked_domains: list[str] = []
    checked_count = 0
    failed_count = 0
    tinyfish_used = 0
    tinyfish_ok = 0

    ranked = sorted(
        candidates,
        key=lambda p: (
            0 if p.get("has_hardcore_link") else 1,
            -((p.get("metrics") or {}).get("likes") or 0),
        ),
    )

    for post in ranked:
        if checked_count >= max_checks:
            break
        ext_urls = post.get("external_urls") or []
        if not ext_urls:
            continue
        best_url = sorted(ext_urls, key=_domain_priority)[0]
        host = (urllib.parse.urlsplit(best_url).hostname or "").lower()
        checked_count += 1

        summary: Optional[str] = None
        gh_summary = _try_github_repo_api(best_url, timeout=timeout)
        if gh_summary:
            summary = gh_summary
        else:
            if tinyfish_key and tinyfish_used < tinyfish_max:
                tinyfish_used += 1
                try:
                    summary = _fetch_via_tinyfish(
                        best_url,
                        api_key=tinyfish_key,
                        base_url=tinyfish_base,
                        timeout=tinyfish_timeout,
                    )
                    if summary:
                        tinyfish_ok += 1
                except Exception as exc:
                    print(f"[Verifier] TinyFish check failed for {host}: {exc}")

            if not summary:
                try:
                    summary = _fetch_http_title(best_url, timeout=timeout)
                except Exception:
                    summary = None

        if summary:
            post["verified_link"] = True
            post["verified_note"] = f"已一跳核验：{summary}"
            if host and host not in checked_domains:
                checked_domains.append(host)
        else:
            failed_count += 1

    if checked_count == 0:
        return f"外部核验 0 次（上限 {max_checks}）：窗口内高优先候选帖无独立外链。"
    dom_str = "、".join(checked_domains[:6]) if checked_domains else "无成功页"
    tf_note = f"，其中 TinyFish 核验 {tinyfish_ok}/{tinyfish_used} 次" if tinyfish_used > 0 else ""
    return (
        f"外部一跳核验共 {checked_count} 次（上限 {max_checks}，成功 {checked_count - failed_count} 次{tf_note}）："
        f"覆盖 {dom_str}（核对页面可达性与标题/核心事实）。"
    )
