from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

OUT_DIR = Path("/home/king/code/x-time")

X_API_URL = "https://kol.xhunt.ai/api/influence?platform=x&sector=ai&kind=top&region=global"
YOUTUBE_API_URL = "https://kol.xhunt.ai/api/influence?platform=youtube&sector=ai&kind=top&region=global"

X_PAGE_URL = "https://kol.xhunt.ai/rank?tab=kol&platform=x&kind=top&region=global&domain=ai"
YOUTUBE_PAGE_URL = "https://kol.xhunt.ai/rank?tab=kol&platform=youtube&kind=top&region=global&domain=ai"


def clean_cell(val: Any) -> str:
    if val is None or val == "":
        return "-"
    cleaned = " ".join(str(val).split())
    return cleaned if cleaned else "-"


def fetch_json(url: str) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "curl/7.68.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def format_x_lines(data: dict[str, Any]) -> list[str]:
    items = sorted(
        data.get("items") or [],
        key=lambda item: (item.get("rank") is None, item.get("rank") or 0),
    )
    meta = data.get("meta") or {}
    updated_at = clean_cell(meta.get("source_updated_at") or meta.get("served_at"))

    lines = [
        "# XHunt AI KOL 榜单 - X (Twitter) Global Top 100",
        f"# 来源页面: {X_PAGE_URL}",
        f"# 数据更新时间: {updated_at}",
        f"# 总人数: {len(items)}",
        "\t".join(
            [
                "排名",
                "名称",
                "账号",
                "粉丝数",
                "影响力分",
                "SmartFollowers(国际)",
                "SmartFollowers(华语)",
                "Soul分",
                "能力标签",
                "主页链接",
            ]
        ),
    ]

    for item in items:
        handle_raw = (item.get("handle") or "").lstrip("@")
        handle = f"@{handle_raw}" if handle_raw else "-"
        sf = item.get("smart_follower_counts") or {}
        details = item.get("details") or {}
        soul_score = (details.get("soul") or {}).get("score")

        model = details.get("model") or {}
        fields = (model.get("cn") or {}).get("fields") or []
        if not fields:
            fields = (model.get("en") or {}).get("fields") or []
        tag_parts = []
        for entry in fields:
            if isinstance(entry, dict):
                for k, v in entry.items():
                    tag_parts.append(f"{k}:{v}")
        tags = ",".join(tag_parts) if tag_parts else "-"

        url = item.get("twitter_url") or (f"https://x.com/{handle_raw}" if handle_raw else "-")

        row = [
            clean_cell(item.get("rank")),
            clean_cell(item.get("name")),
            clean_cell(handle),
            clean_cell(item.get("followers")),
            clean_cell(item.get("score")),
            clean_cell(sf.get("international")),
            clean_cell(sf.get("cn")),
            clean_cell(soul_score),
            clean_cell(tags),
            clean_cell(url),
        ]
        lines.append("\t".join(row))

    return lines


def format_youtube_lines(data: dict[str, Any]) -> list[str]:
    items = sorted(
        data.get("items") or [],
        key=lambda item: (item.get("rank") is None, item.get("rank") or 0),
    )
    meta = data.get("meta") or {}
    weekly_updated = clean_cell(meta.get("weekly_score_updated_at"))
    daily_updated = clean_cell(meta.get("daily_updated_at"))

    lines = [
        "# XHunt AI KOL 榜单 - YouTube Global Top 100",
        f"# 来源页面: {YOUTUBE_PAGE_URL}",
        f"# 周榜更新时间: {weekly_updated} | 日常统计更新时间: {daily_updated}",
        f"# 总频道数: {len(items)}",
        "\t".join(
            [
                "排名",
                "频道名称",
                "账号",
                "订阅数",
                "综合评分",
                "中位播放量",
                "近30天长视频数",
                "最近更新",
                "语言",
                "Handle链接",
                "频道链接",
            ]
        ),
    ]

    for item in items:
        handle_raw = (item.get("handle") or "").lstrip("@")
        handle = f"@{handle_raw}" if handle_raw else (item.get("channel_id") or "-")

        mv = item.get("median_views")
        if isinstance(mv, float) and mv.is_integer():
            mv = int(mv)

        handle_url = f"https://www.youtube.com/@{handle_raw}" if handle_raw else "-"
        profile_url = item.get("profile_url")

        row = [
            clean_cell(item.get("rank")),
            clean_cell(item.get("name")),
            clean_cell(handle),
            clean_cell(item.get("subscribers")),
            clean_cell(item.get("score")),
            clean_cell(mv),
            clean_cell(item.get("recent_long_30d")),
            clean_cell(item.get("latest_upload")),
            clean_cell(item.get("language")),
            clean_cell(handle_url),
            clean_cell(profile_url),
        ]
        lines.append("\t".join(row))

    return lines


def main() -> None:
    x_data = fetch_json(X_API_URL)
    yt_data = fetch_json(YOUTUBE_API_URL)

    x_items = x_data.get("items") or []
    yt_items = yt_data.get("items") or []
    assert len(x_items) > 0, "X items list is empty"
    assert len(yt_items) > 0, "YouTube items list is empty"

    x_lines = format_x_lines(x_data)
    yt_lines = format_youtube_lines(yt_data)

    x_path = OUT_DIR / "x_ai_kol_top100.txt"
    yt_path = OUT_DIR / "youtube_ai_kol_top100.txt"
    all_path = OUT_DIR / "xhunt_ai_kol_all.txt"

    x_path.write_text("\n".join(x_lines) + "\n", encoding="utf-8")
    yt_path.write_text("\n".join(yt_lines) + "\n", encoding="utf-8")
    all_path.write_text("\n".join(x_lines + [""] + yt_lines) + "\n", encoding="utf-8")

    print(f"Saved {len(x_items)} X KOLs -> {x_path}")
    print(f"Saved {len(yt_items)} YouTube KOLs -> {yt_path}")
    print(f"Saved combined list -> {all_path}")


if __name__ == "__main__":
    main()
