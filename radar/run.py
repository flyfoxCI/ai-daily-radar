from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from radar.config_loader import load_config, load_handles
from radar.curator import curate_and_assemble
from radar.verifier import verify_candidate_links
from radar.x_reader import XPostReader
from radar.xhunt_client import XHuntClient

DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")


def _resolve_timezone(tz_name: str) -> timezone:
    name = (tz_name or "Asia/Shanghai").strip()
    if name in ("Asia/Shanghai", "Asia/Taipei", "Asia/Hong_Kong", "Asia/Singapore", "CST"):
        return timezone(timedelta(hours=8))
    if name.upper() == "UTC":
        return timezone.utc
    m = re.match(r"^UTC([+-])(\d{1,2})$", name, re.I)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(timedelta(hours=sign * int(m.group(2))))
    return timezone(timedelta(hours=8))


def _write_site_bundles(site_dir: Path, day_payload: dict[str, Any], embed_recent_days: int) -> None:
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    date_str = day_payload["meta"]["date"]
    day_path = data_dir / f"{date_str}.json"
    day_path.write_text(json.dumps(day_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Rebuild index.json from all archived YYYY-MM-DD.json files
    all_days: list[tuple[str, dict[str, Any]]] = []
    for f in sorted(data_dir.iterdir(), reverse=True):
        m = DATE_FILE_RE.match(f.name)
        if not m or not f.is_file():
            continue
        try:
            obj = json.loads(f.read_text(encoding="utf-8"))
            all_days.append((m.group(1), obj))
        except Exception:
            continue

    all_days.sort(key=lambda pair: pair[0], reverse=True)
    index_entries = []
    for dt_s, obj in all_days:
        meta = obj.get("meta") or {}
        counts = meta.get("counts") or {}
        index_entries.append(
            {
                "date": dt_s,
                "observation": meta.get("observation") or "",
                "count": counts.get("total", len(obj.get("items") or [])),
                "breakout": counts.get("breakout", 0),
                "max_likes": meta.get("max_likes", 0),
                "file": f"{dt_s}.json",
            }
        )

    index_obj = {
        "days": index_entries,
        "latest": index_entries[0]["date"] if index_entries else date_str,
    }
    (data_dir / "index.json").write_text(json.dumps(index_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    embed_days = {dt_s: obj for dt_s, obj in all_days[: max(1, embed_recent_days)]}
    embed_bundle = {"index": index_obj, "days": embed_days}
    embed_js = "window.__RADAR_EMBED__=" + json.dumps(embed_bundle, ensure_ascii=False) + ";\n"
    (site_dir / "data-embed.js").write_text(embed_js, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AI Daily Radar 24h pipeline.")
    parser.add_argument("--config", default="config/config.yaml", help="Path to config.yaml")
    parser.add_argument("--date", default="", help="Optional date label override (YYYY-MM-DD)")
    args = parser.parse_args()

    cfg_path = Path(args.config).resolve()
    cfg = load_config(cfg_path)
    project_root = Path(cfg["_project_root"])

    site_cfg = cfg.get("site") or {}
    sources_cfg = cfg.get("sources") or {}
    xr_cfg = sources_cfg.get("x_reader") or {}
    xh_cfg = sources_cfg.get("xhunt") or {}
    ver_cfg = cfg.get("verification") or {}

    tz = _resolve_timezone(str(site_cfg.get("timezone") or "Asia/Shanghai"))
    collected_at_utc = datetime.now(timezone.utc)
    window_hours = int(site_cfg.get("window_hours") or 24)
    recent_boost_hours = int(site_cfg.get("recent_boost_hours") or 6)
    window_end = collected_at_utc
    window_start = window_end - timedelta(hours=window_hours)
    date_str = args.date.strip() if args.date.strip() else window_end.astimezone(tz).strftime("%Y-%m-%d")

    handles_path = Path(xr_cfg.get("handles_file") or "config/kol_handles.txt")
    if not handles_path.is_absolute():
        handles_path = project_root / handles_path
    handles = load_handles(handles_path)
    handles_lower = {h.lstrip("@").lower() for h in handles}

    print(f"[Radar] Date={date_str} | Window={window_hours}h | KOL Pool={len(handles)} handles")

    x_reader = XPostReader(xr_cfg)
    list_posts: list[dict[str, Any]] = []
    spillover_posts: list[dict[str, Any]] = []
    list_cov = "配置中已关闭 x-post-reader 主路。"

    if xr_cfg.get("enabled", True):
        pool_res = x_reader.collect_pool_24h(
            handles=handles,
            window_start=window_start,
            window_end=window_end,
            recent_boost_hours=recent_boost_hours,
        )
        list_posts = pool_res["list_posts"]
        spillover_posts = pool_res["spillover_posts"]
        list_cov = pool_res["coverage_note"]
        print(f"[Radar] x-post-reader: {len(list_posts)} list posts, {len(spillover_posts)} spillover posts")

    existing_ids = {p["id"] for p in list_posts + spillover_posts}
    xh_client = XHuntClient(xh_cfg)
    xh_res = xh_client.collect_breakout_24h(
        x_reader=x_reader,
        kol_handles_lower=handles_lower,
        existing_ids=existing_ids,
        window_start=window_start,
        window_end=window_end,
        recent_boost_hours=recent_boost_hours,
    )
    xhunt_posts = xh_res["candidates"]
    print(f"[Radar] XHunt ({xh_res['status']}): {len(xhunt_posts)} breakout candidates")

    all_candidates = list_posts + spillover_posts + xhunt_posts
    ext_cov = verify_candidate_links(all_candidates, ver_cfg)
    print(f"[Radar] Link verification: {ext_cov}")

    day_payload = curate_and_assemble(
        candidates=all_candidates,
        cfg=cfg,
        window_start=window_start,
        window_end=window_end,
        collected_at_utc=collected_at_utc,
        coverage_parts={
            "list": list_cov,
            "xhunt": xh_res["coverage_note"],
            "credits": xh_res["credits_note"],
            "external_pages": ext_cov,
        },
        date_str=date_str,
        tz=tz,
    )

    site_dir = Path(site_cfg.get("output_dir") or "site")
    if not site_dir.is_absolute():
        site_dir = project_root / site_dir
    embed_days = int(site_cfg.get("embed_recent_days") or 14)
    _write_site_bundles(site_dir, day_payload, embed_recent_days=embed_days)

    counts = day_payload["meta"]["counts"]
    print(
        f"[Radar] Done -> {site_dir}/data/{date_str}.json "
        f"(total={counts['total']}, breakout={counts['breakout']}, mode={day_payload['meta']['curation_mode']})"
    )


if __name__ == "__main__":
    main()
