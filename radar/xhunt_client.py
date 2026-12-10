from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Optional

from radar.x_reader import XPostReader, _has_hardcore_link

STATUS_ID_RE = re.compile(r"/status/(\d{10,25})")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
NON_ZH_EN_SCRIPT_RE = re.compile(r"[\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f]")
SPAM_BAIT_RE = re.compile(
    r"(财富自由|买比特币|百倍币|千倍币|空投教程|躺赚|暴富|贴进\s*GPT|粘贴进\s*GPT|改变命运的\d+条|"
    r"copy\s+and\s+paste\s+this\s+prompt\s+to\s+get\s+rich|comment\s+[\"']?[A-Za-z0-9]+[\"']?\s+and\s+i'?ll\s+dm)",
    re.I,
)


def is_noise_or_foreign_spam(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return True
    if SPAM_BAIT_RE.search(s):
        return True
    cjk_count = len(CJK_RE.findall(s))
    latin_count = len(LATIN_RE.findall(s))
    if NON_ZH_EN_SCRIPT_RE.search(s) and cjk_count < 4:
        return True
    if cjk_count < 4 and latin_count < 15:
        return True
    return False


def _parse_mcp_body(raw_body: str, content_type: str) -> dict[str, Any]:
    body = raw_body.strip()
    if "text/event-stream" in content_type.lower() or body.startswith("event:") or body.startswith("data:"):
        last_json: Optional[dict[str, Any]] = None
        for line in body.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload_str = line[5:].strip()
                if not payload_str or payload_str == "[DONE]":
                    continue
                try:
                    parsed = json.loads(payload_str)
                    if isinstance(parsed, dict):
                        last_json = parsed
                except ValueError:
                    continue
        if last_json is not None:
            return last_json
        raise ValueError("No valid JSON-RPC object found in SSE stream")
    return json.loads(body)


def _extract_mcp_tool_payload(rpc_resp: dict[str, Any]) -> dict[str, Any]:
    if "error" in rpc_resp and rpc_resp["error"]:
        err = rpc_resp["error"]
        raise RuntimeError(f"MCP error {err.get('code')}: {err.get('message')}")
    result = rpc_resp.get("result") or {}
    if result.get("isError"):
        texts = [c.get("text", "") for c in (result.get("content") or []) if isinstance(c, dict)]
        raise RuntimeError("MCP tool returned error: " + " ".join(texts))
    sc = result.get("structuredContent")
    if isinstance(sc, dict):
        return sc
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
            try:
                parsed = json.loads(item["text"])
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                continue
    return result if isinstance(result, dict) else {}


class XHuntClient:
    """XHunt Influence client supporting Hosted MCP (Streamable HTTP JSON-RPC) + REST v1 fallback."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.enabled = bool(cfg.get("enabled", True))
        self.mode = str(cfg.get("mode") or "auto").strip().lower()
        self.mcp_url = str(cfg.get("mcp_url") or "https://mcp.xhunt.ai/mcp").strip()
        self.rest_base_url = str(cfg.get("rest_base_url") or "https://mcp.xhunt.ai").rstrip("/")
        self.api_key = str(cfg.get("api_key") or "").strip()
        self.user_agent = str(cfg.get("user_agent") or "XHunt-Influence-Client/0.1.0").strip()
        self.extra_headers = dict(cfg.get("extra_headers") or {})
        self.sector = str(cfg.get("sector") or "ai").strip()
        self.regions = list(cfg.get("regions") or ["en", "cn"])
        self.filter_hot_domain_tag = str(cfg.get("filter_hot_domain_tag") or "ai").strip().lower()
        self.max_sf_checks = int(cfg.get("max_smart_follower_checks") or 10)
        self.timeout = int(cfg.get("timeout_seconds") or 25)

        self._mcp_session_id: Optional[str] = None
        self._mcp_rpc_id = 0
        self._active_transport = ""
        self.credits_used = 0

    def _mcp_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
            "X-API-Key": self.api_key,
            "User-Agent": self.user_agent,
            "Connection": "close",
        }
        if self._mcp_session_id:
            headers["Mcp-Session-Id"] = self._mcp_session_id
        for k, v in self.extra_headers.items():
            headers[str(k)] = str(v)
        return headers

    def _mcp_post(self, payload: dict[str, Any], expect_response: bool = True) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.mcp_url, data=body, headers=self._mcp_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
            if sid:
                self._mcp_session_id = sid
            raw = resp.read().decode("utf-8", "replace")
            if not expect_response or not raw.strip():
                return {}
            ctype = resp.headers.get("content-type") or ""
            return _parse_mcp_body(raw, ctype)

    def _mcp_initialize(self) -> None:
        self._mcp_rpc_id += 1
        init_payload = {
            "jsonrpc": "2.0",
            "id": self._mcp_rpc_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ai-daily-radar", "version": "1.0.0"},
            },
        }
        resp = self._mcp_post(init_payload, expect_response=True)
        if resp.get("error"):
            raise RuntimeError(f"MCP initialize failed: {resp['error']}")
        try:
            self._mcp_post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_response=False)
        except Exception:
            pass

    def _mcp_call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._mcp_rpc_id == 0:
            self._mcp_initialize()
        self._mcp_rpc_id += 1
        rpc = {
            "jsonrpc": "2.0",
            "id": self._mcp_rpc_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        resp = self._mcp_post(rpc, expect_response=True)
        data = _extract_mcp_tool_payload(resp)
        charged = ((data.get("_client") or {}).get("credits_charged"))
        if isinstance(charged, int):
            self.credits_used += charged
        return data

    def _rest_get(self, path: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        url = self.rest_base_url + path
        if params:
            clean_params = {k: v for k, v in params.items() if v is not None}
            if clean_params:
                url += "?" + urllib.parse.urlencode(clean_params)
        headers = {
            "X-API-Key": self.api_key,
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Connection": "close",
        }
        for k, v in self.extra_headers.items():
            headers[str(k)] = str(v)
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            charged = resp.headers.get("x-credits-charged") or ""
            if charged.isdigit():
                self.credits_used += int(charged)
            return json.loads(resp.read().decode("utf-8"))

    def _call(self, mcp_tool: str, mcp_args: dict[str, Any], rest_path: str, rest_params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if self._active_transport == "rest" or self.mode == "rest":
            self._active_transport = "rest"
            return self._rest_get(rest_path, rest_params)
        if self.mode in ("mcp", "auto"):
            try:
                res = self._mcp_call_tool(mcp_tool, mcp_args)
                self._active_transport = "mcp"
                return res
            except Exception as exc:
                if self.mode == "mcp":
                    raise
                print(f"[XHunt] MCP call ({mcp_tool}) failed ({exc}), falling back to REST v1")
                self._active_transport = "rest"
                return self._rest_get(rest_path, rest_params)
        return self._rest_get(rest_path, rest_params)

    def get_usage(self) -> Optional[dict[str, Any]]:
        try:
            return self._call("get_usage", {}, "/api/v1/usage", None)
        except Exception:
            return None

    def get_smart_followers(self, handle: str) -> Optional[dict[str, Any]]:
        clean = handle.lstrip("@")
        try:
            return self._call(
                "get_smart_followers",
                {"handle": clean, "sector": self.sector},
                f"/api/v1/kols/{urllib.parse.quote(clean)}/smart-followers",
                {"sector": self.sector},
            )
        except Exception:
            return None

    def collect_breakout_24h(
        self,
        x_reader: XPostReader,
        kol_handles_lower: set[str],
        existing_ids: set[str],
        window_start: datetime,
        window_end: datetime,
        recent_boost_hours: int = 6,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {
                "status": "disabled",
                "candidates": [],
                "coverage_note": "配置中已关闭 XHunt 破圈通道（sources.xhunt.enabled = false）。",
                "credits_note": "XHunt 未启用（0 credit）",
            }
        if not self.api_key:
            return {
                "status": "skipped_no_key",
                "candidates": [],
                "coverage_note": "未配置 XHUNT_API_KEY，已优雅降级跳过 XHunt 破圈通道（仅使用 x-post-reader 精选池 + List 外溢）。配置 XHUNT_API_KEY 后将自动启用 MCP/REST 破圈抓取。",
                "credits_note": "XHunt 未配置 Key（0 credit）",
            }

        usage_before = self.get_usage()
        raw_rows: list[tuple[str, str, dict[str, Any]]] = []
        feed_errors: list[str] = []
        hot_total = 0
        hot_kept = 0

        for kind, tool_name in (("rising-tweets", "get_rising_tweets"), ("hot-tweets", "get_hot_tweets")):
            for region in self.regions:
                try:
                    resp = self._call(
                        tool_name,
                        {"sector": self.sector, "region": region},
                        f"/api/v1/trending/{kind}",
                        {"sector": self.sector, "region": region},
                    )
                    items = resp.get("items") or []
                    for row in items:
                        if kind == "hot-tweets":
                            hot_total += 1
                            domain_tag = str(((row.get("tweet") or {}).get("ai") or {}).get("domain_tag") or "").lower()
                            if self.filter_hot_domain_tag and domain_tag and domain_tag != self.filter_hot_domain_tag:
                                continue
                            hot_kept += 1
                        raw_rows.append((kind, region, row))
                except urllib.error.HTTPError as exc:
                    feed_errors.append(f"{kind}/{region}: HTTP {exc.code}")
                except Exception as exc:
                    feed_errors.append(f"{kind}/{region}: {exc}")

        # Deduplicate and exclude existing KOL pool members
        excluded_members: set[str] = set()
        candidate_meta: dict[str, dict[str, Any]] = {}
        for kind, region, row in raw_rows:
            tw = row.get("tweet") or {}
            prof = tw.get("profile") or {}
            handle = str(row.get("handle") or prof.get("username_raw") or "").lstrip("@")
            tid = str(row.get("id") or tw.get("id") or "").strip()
            if not tid:
                link = str(tw.get("link") or row.get("tweet_url") or "")
                m = STATUS_ID_RE.search(link)
                if m:
                    tid = m.group(1)
            if not tid or not tid.isdigit():
                continue
            if handle and handle.lower() in kol_handles_lower:
                excluded_members.add(handle)
                continue
            if tid in existing_ids:
                continue
            tag_label = f"XHunt {region} {'增速榜' if kind == 'rising-tweets' else '热帖榜'} #{row.get('rank') or '?'}"
            existing = candidate_meta.get(tid)
            if existing:
                existing["origins"].append(tag_label)
                existing["regions"].add(region)
            else:
                candidate_meta[tid] = {
                    "id": tid,
                    "handle": handle,
                    "origins": [tag_label],
                    "regions": {region},
                    "burst_speed": row.get("burst_speed"),
                    "xhunt_abstract": ((tw.get("ai") or {}).get("abstract_cn") or (tw.get("ai") or {}).get("title_cn") or ""),
                }

        # Re-verify every breakout candidate via x-post-reader single post lookup
        verified_candidates: list[dict[str, Any]] = []
        recent_cutoff = window_end - timedelta(hours=recent_boost_hours)
        reverify_ok = 0
        spam_filtered = 0
        for tid, meta in candidate_meta.items():
            detail = x_reader.fetch_single_post(meta["handle"] or None, tid)
            if not detail:
                continue
            reverify_ok += 1
            dt = detail.get("created_at_dt")
            if dt and (dt < window_start or dt > window_end):
                continue
            if detail.get("author") and detail["author"].lower() in kol_handles_lower:
                excluded_members.add(detail["author"])
                continue
            text = detail.get("text") or ""
            if is_noise_or_foreign_spam(text):
                spam_filtered += 1
                continue
            detail["source_label"] = "破圈上升"
            detail["breakout_origin"] = "、".join(meta["origins"])
            detail["breakout_region"] = "cn" if ("cn" in meta["regions"] or CJK_RE.search(text)) else "en"
            detail["xhunt_abstract"] = meta.get("xhunt_abstract") or ""
            detail["is_recent_boost"] = bool(dt and dt >= recent_cutoff)
            detail["has_hardcore_link"] = _has_hardcore_link(detail.get("external_urls") or [])
            detail["verified_link"] = False
            detail["verified_note"] = ""
            detail["smart_followers_note"] = ""
            verified_candidates.append(detail)

        # Smart-followers background check interleaved across cn and en unfamiliar breakout authors
        def _eng_key(p: dict[str, Any]) -> int:
            return int(p["metrics"]["likes"] + p["metrics"]["reposts"] * 2 + p["metrics"]["replies"])

        cn_sorted = sorted([c for c in verified_candidates if c.get("breakout_region") == "cn"], key=_eng_key, reverse=True)
        en_sorted = sorted([c for c in verified_candidates if c.get("breakout_region") != "cn"], key=_eng_key, reverse=True)
        interleaved: list[dict[str, Any]] = []
        max_len = max(len(cn_sorted), len(en_sorted))
        for i in range(max_len):
            if i < len(cn_sorted):
                interleaved.append(cn_sorted[i])
            if i < len(en_sorted):
                interleaved.append(en_sorted[i])

        sf_checked: list[str] = []
        filtered_candidates: list[dict[str, Any]] = []
        for cand in interleaved:
            followers = cand.get("author_followers")
            author = cand.get("author") or ""
            if author and (followers is None or followers < 100000) and len(sf_checked) < self.max_sf_checks:
                sf_checked.append(author)
                sf_data = self.get_smart_followers(author)
                if isinstance(sf_data, dict):
                    data_block = sf_data.get("data") or sf_data
                    g_total = ((data_block.get("global") or {}).get("total_count"))
                    top_items = ((data_block.get("top") or {}).get("items")) or []
                    top_names = [str(it.get("name") or it.get("handle") or "") for it in top_items[:3] if isinstance(it, dict)]
                    if g_total == 0 and not top_names and not cand.get("has_hardcore_link") and (followers or 0) < 50000:
                        continue
                    note_parts = []
                    if g_total is not None:
                        note_parts.append(f"全球 {g_total}")
                    if top_names:
                        note_parts.append("含 " + "、".join(top_names))
                    if note_parts:
                        cand["smart_followers_note"] = "XHunt AI Smart Followers：" + "，".join(note_parts)
            filtered_candidates.append(cand)

        usage_after = self.get_usage()
        transport_label = "XHunt Hosted MCP" if self._active_transport == "mcp" else "XHunt REST v1"
        spam_note = f"（已预过滤 {spam_filtered} 条非AI营销/外语水帖）" if spam_filtered else ""
        coverage_note = (
            f"{transport_label}（sector={self.sector}，regions={'/'.join(self.regions)}）："
            + f"拉取 rising/hot 共 {len(raw_rows)} 条（hot-tweets 按 domain_tag={self.filter_hot_domain_tag} 保留 {hot_kept}/{hot_total}）"
            + (f"；异常：{'; '.join(feed_errors)}" if feed_errors else "，无降级")
            + f"。剔除精选池内成员 {len(excluded_members)} 位"
            + (f"（{', '.join(sorted(excluded_members)[:8])}）" if excluded_members else "")
            + f"；破圈候选经 x-post-reader 复核存活 {reverify_ok}/{len(candidate_meta)} 条，窗口内保留 {len(filtered_candidates)} 条{spam_note}；"
            + f"陌生作者 smart-followers 背调 {len(sf_checked)} 次"
            + (f"（{', '.join(sf_checked)}）" if sf_checked else "")
            + "。"
        )

        credits_note = f"XHunt 本次消耗约 {self.credits_used} credit"
        if isinstance(usage_after, dict):
            plan = usage_after.get("plan") or ((usage_after.get("data") or {}).get("plan"))
            rem = usage_after.get("remaining") or ((usage_after.get("data") or {}).get("remaining"))
            if plan or rem is not None:
                credits_note += f"（套餐：{plan or '-'}，剩余额度：{rem if rem is not None else '-'}）"
        elif usage_before is None and feed_errors:
            credits_note += "（用量接口不可得）"

        return {
            "status": "ok" if not feed_errors else "partial",
            "candidates": filtered_candidates,
            "coverage_note": coverage_note,
            "credits_note": credits_note,
        }
