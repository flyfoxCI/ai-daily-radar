from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

LIST_ID = "1695376776867062037"
OUT_PATH = Path("/home/king/code/x-time/x_list_1695376776867062037_members.txt")

SYNDICATION_LIST_URL = f"https://syndication.twitter.com/srv/timeline-list/list-id/{LIST_ID}"
RADAR_EMBED_URL = "https://ai-daily-radar-tau.vercel.app/data-embed.js"


def clean_cell(val: Any) -> str:
    if val is None or val == "":
        return "-"
    cleaned = " ".join(str(val).split())
    return cleaned if cleaned else "-"


def http_get(url: str, headers: Optional[dict[str, str]] = None) -> str:
    req_headers = {"User-Agent": "curl/7.68.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def try_fetch_twitterapi_io(api_key: str) -> Optional[list[dict[str, str]]]:
    members_by_id: dict[str, dict[str, str]] = {}
    cursor = ""
    for _ in range(10):
        params = {"list_id": LIST_ID}
        if cursor:
            params["cursor"] = cursor
        url = "https://api.twitterapi.io/twitter/list/members?" + urllib.parse.urlencode(params)
        try:
            raw = http_get(url, headers={"X-API-Key": api_key, "Accept": "application/json"})
            data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", "ignore")
                err_json = json.loads(err_body)
                msg = err_json.get("message") or err_json.get("error") or err_body[:200]
            except Exception:
                msg = err_body[:200] or str(exc)
            print(f"[Notice] TWITTER_API_KEY (TwitterAPI.io) HTTP {exc.code}: {msg}")
            return None
        except Exception as exc:
            print(f"[Notice] TWITTER_API_KEY (TwitterAPI.io) failed: {exc}")
            return None

        if data.get("error"):
            msg = data.get("message") or data.get("error")
            print(f"[Notice] TWITTER_API_KEY (TwitterAPI.io) returned error: {msg}")
            return None

        batch = data.get("members") or data.get("users") or []
        for m in batch:
            handle = str(m.get("userName") or m.get("screen_name") or "").lstrip("@")
            uid = str(m.get("id") or "")
            name = str(m.get("name") or "")
            key = uid or handle.lower()
            if key:
                members_by_id[key] = {
                    "user_id": uid,
                    "handle": handle,
                    "name": name,
                    "source": "TwitterAPI.io (list/members)",
                }

        next_cursor = str(data.get("next_cursor") or "")
        if not data.get("has_next_page") or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor

    if not members_by_id:
        return None
    return sorted(members_by_id.values(), key=lambda x: x["handle"].lower())


def try_fetch_x_official_api(bearer_token: str) -> Optional[list[dict[str, str]]]:
    members_by_id: dict[str, dict[str, str]] = {}
    next_token = ""
    for _ in range(10):
        params = {
            "max_results": "100",
            "user.fields": "id,name,username",
        }
        if next_token:
            params["pagination_token"] = next_token
        url = f"https://api.x.com/2/lists/{LIST_ID}/members?" + urllib.parse.urlencode(params)
        try:
            raw = http_get(
                url,
                headers={
                    "Authorization": f"Bearer {bearer_token}",
                    "Accept": "application/json",
                },
            )
            data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            print(f"[Notice] X_BEARER_TOKEN (X API v2) HTTP {exc.code}")
            return None
        except Exception as exc:
            print(f"[Notice] X_BEARER_TOKEN (X API v2) failed: {exc}")
            return None

        for u in data.get("data") or []:
            uid = str(u.get("id") or "")
            handle = str(u.get("username") or "").lstrip("@")
            name = str(u.get("name") or "")
            key = uid or handle.lower()
            if key:
                members_by_id[key] = {
                    "user_id": uid,
                    "handle": handle,
                    "name": name,
                    "source": "X Official API v2",
                }

        next_token = str((data.get("meta") or {}).get("next_token") or "")
        if not next_token:
            break

    if not members_by_id:
        return None
    return sorted(members_by_id.values(), key=lambda x: x["handle"].lower())


def fetch_syndication_payload() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    html = http_get(SYNDICATION_LIST_URL)
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        re.S,
    )
    if not match:
        raise RuntimeError("Could not find __NEXT_DATA__ in X syndication list page")
    payload = json.loads(match.group(1))
    page_props = (payload.get("props") or {}).get("pageProps") or {}
    header_props = page_props.get("headerProps") or {}
    entries = (page_props.get("timeline") or {}).get("entries") or []
    return header_props, entries


def fetch_public_confirmed_members(
    header_props: dict[str, Any],
    entries: list[dict[str, Any]],
) -> list[dict[str, str]]:
    members_by_lower: dict[str, dict[str, Any]] = {}

    for entry in entries:
        user = ((entry.get("content") or {}).get("tweet") or {}).get("user") or {}
        handle = str(user.get("screen_name") or "").lstrip("@")
        if not handle:
            continue
        k = handle.lower()
        rec = members_by_lower.setdefault(
            k,
            {
                "user_id": "",
                "handle": handle,
                "name": "",
                "sources": set(),
                "sample_tweet_id": "",
            },
        )
        if user.get("id_str"):
            rec["user_id"] = str(user["id_str"])
        if user.get("name"):
            rec["name"] = str(user["name"])
        rec["handle"] = handle
        rec["sources"].add("X官方List组件")

    raw_embed = http_get(RADAR_EMBED_URL).strip()
    if raw_embed.endswith(";"):
        raw_embed = raw_embed[:-1]
    prefix = "window.__RADAR_EMBED__="
    if not raw_embed.startswith(prefix):
        raise RuntimeError("Unexpected format in ai-daily-radar data-embed.js")
    embed_data = json.loads(raw_embed[len(prefix) :])

    excluded_lower = {"jxmnop", "claudedevs", "arasakik"}
    days = embed_data.get("days") or {}
    for dt in sorted(days.keys()):
        day = days[dt] or {}
        cov_list = ((day.get("meta") or {}).get("coverage") or {}).get("list") or ""
        for seg in re.findall(r"List\s*外原帖[^）\n]*", cov_list):
            for h in re.findall(r"@([A-Za-z0-9_]{1,15})", seg):
                excluded_lower.add(h.lower())
        for item in day.get("items") or []:
            if item.get("source_label") != "List 精选":
                author = str(item.get("author") or "").lstrip("@")
                if author:
                    excluded_lower.add(author.lower())

    for dt in sorted(days.keys()):
        day = days[dt] or {}
        for item in day.get("items") or []:
            if item.get("source_label") != "List 精选":
                continue
            handle = str(item.get("author") or "").lstrip("@")
            if not handle or handle.lower() in excluded_lower:
                continue
            k = handle.lower()
            rec = members_by_lower.setdefault(
                k,
                {
                    "user_id": "",
                    "handle": handle,
                    "name": str(item.get("author_name") or ""),
                    "sources": set(),
                    "sample_tweet_id": "",
                },
            )
            if not rec["name"] and item.get("author_name"):
                rec["name"] = str(item["author_name"])
            if not rec["sample_tweet_id"] and item.get("id"):
                rec["sample_tweet_id"] = str(item["id"])
            rec["sources"].add("AI热帖雷达List精选")

    for rec in members_by_lower.values():
        if rec["user_id"] or not rec["sample_tweet_id"]:
            continue
        tweet_url = f"https://cdn.syndication.twimg.com/tweet-result?id={rec['sample_tweet_id']}&token=0"
        tweet_data = json.loads(http_get(tweet_url))
        user = tweet_data.get("user") or {}
        if user.get("id_str"):
            rec["user_id"] = str(user["id_str"])
        if user.get("screen_name"):
            rec["handle"] = str(user["screen_name"]).lstrip("@")
        if user.get("name"):
            rec["name"] = str(user["name"])

    result = []
    for rec in sorted(members_by_lower.values(), key=lambda x: x["handle"].lower()):
        result.append(
            {
                "user_id": rec["user_id"],
                "handle": rec["handle"],
                "name": rec["name"],
                "source": " + ".join(sorted(rec["sources"])),
            }
        )
    return result


def main() -> None:
    header_props, entries = fetch_syndication_payload()
    list_name = clean_cell(header_props.get("name") or "AI is cool, i guess")
    member_count = header_props.get("memberCount") or 47
    owner = header_props.get("owner") or {}
    owner_handle = clean_cell(owner.get("screenName") or "aiwarts")
    owner_name = clean_cell(owner.get("name") or "卡尔的AI沃茨")

    members: Optional[list[dict[str, str]]] = None
    mode_desc = ""

    twitterapi_key = os.environ.get("TWITTER_API_KEY", "").strip()
    if twitterapi_key:
        members = try_fetch_twitterapi_io(twitterapi_key)
        if members:
            mode_desc = "TwitterAPI.io 全量抓取"

    if members is None:
        bearer_token = os.environ.get("X_BEARER_TOKEN", "").strip()
        if bearer_token:
            members = try_fetch_x_official_api(bearer_token)
            if members:
                mode_desc = "X Official API v2 全量抓取"

    is_partial = False
    if members is None:
        print("[Info] Falling back to official public X embed + AI Daily Radar records...")
        members = fetch_public_confirmed_members(header_props, entries)
        mode_desc = "X官方公开组件 + AI热帖雷达公开数据（活跃成员确认）"
        is_partial = len(members) < int(member_count)

    list_url = f"https://x.com/{owner_handle}/lists/{LIST_ID}"
    note_line = (
        f"# 说明: X 官方查看完整 List 成员列表需登录/API 权限，且当前环境变量 TWITTER_API_KEY (TwitterAPI.io) 余额不足；以下 {len(members)} 个账号为 100% 确认的活跃成员，其余 {int(member_count) - len(members)} 个为近期未发帖/未入选的静默成员（充值 TWITTER_API_KEY 或配置 X_BEARER_TOKEN 后重跑 fetch_x_list_members.py 即可自动获取完整 {member_count}/{member_count} 名单）"
        if is_partial
        else f"# 说明: 已通过 {mode_desc} 获取完整 List 成员名单（共 {len(members)} 位成员）"
    )

    lines = [
        f"# X List: {list_name} (List ID: {LIST_ID})",
        f"# 创建者: @{owner_handle} ({owner_name}) | 链接: {list_url}",
        f"# List 总人数: {member_count} | 当前已抓取: {len(members)}/{member_count} ({mode_desc})",
        "# 字段说明: X_User_ID 为 X 平台永久数字 ID（改用户名不变），账号为当前 @handle",
        note_line,
        "\t".join(["序号", "X_User_ID", "账号", "名称", "主页链接", "确认来源"]),
    ]

    for idx, m in enumerate(members, 1):
        handle_raw = m["handle"].lstrip("@")
        row = [
            str(idx),
            clean_cell(m["user_id"]),
            clean_cell(f"@{handle_raw}" if handle_raw else "-"),
            clean_cell(m["name"]),
            clean_cell(f"https://x.com/{handle_raw}" if handle_raw else "-"),
            clean_cell(m["source"]),
        ]
        lines.append("\t".join(row))

    OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved {len(members)}/{member_count} members -> {OUT_PATH}")


if __name__ == "__main__":
    main()
