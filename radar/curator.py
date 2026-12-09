from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

SECTION_TITLES = {
    "A": "模型与推理",
    "B": "Agent 与工作流",
    "C": "工具与产品更新",
    "D": "开源与论文",
    "E": "新叙事追踪",
    "F": "行动清单",
}

OFFICIAL_ACCOUNTS = {
    "openai",
    "anthropicai",
    "claudeai",
    "claudedevs",
    "googleai",
    "googledeepmind",
    "gemini_notebook",
    "aiatmeta",
    "nvidiaai",
    "huggingface",
    "manusai",
    "sama",
    "gdb",
    "darioamodei",
    "demishassabis",
    "drfeifei",
    "karpathy",
    "ilyasut",
    "jeffdean",
    "ylecun",
    "andrewyng",
    "drjimfan",
    "aravsrinivas",
    "rauchg",
    "garrytan",
}

AI_KEYWORDS_RE = re.compile(
    r"\b(ai|llm|gpt|claude|gemini|grok|qwen|deepseek|llama|mistral|minimax|kimi|seedance|vidu|sora|kling|"
    r"agent|agents|mcp|skill|skills|harness|codex|cursor|antigravity|copilot|rag|benchmark|eval|inference|"
    r"gpu|tpu|cuda|nvidia|openai|anthropic|deepmind|huggingface|arxiv|transformer|diffusion|multimodal|"
    r"reasoning|token|tokens|prompt|rlhf|lora|quantiz|vllm|ollama|github\.com|open.?source|model|models)\b|"
    r"(大模型|人工智能|智能体|提示词|开源|推理|算力|多模态|工作流|论文|模型|量化|微调|芯片|视频生成)",
    re.I,
)

BENCHMARK_RE = re.compile(
    r"\b(benchmark|eval|test|tested|testing|vs\.?|compare|comparison|latency|tps|throughput|repro|flaw|bug|myth)\b|"
    r"(实测|对比|评测|翻车|反驳|复现|跑分|延迟|吞吐|实测下来|上手试)",
    re.I,
)

CAT_PATTERNS = {
    "A": re.compile(r"\b(gpt|claude|gemini|qwen|deepseek|llama|minimax|reasoning|inference|quantiz|tps|gpu|nvidia|model|llm|token)\b|(模型|推理|量化|算力|芯片|基准)", re.I),
    "B": re.compile(r"\b(agent|agents|mcp|skill|harness|workflow|codex|cursor|claude code|automation|subagent|rag|memory)\b|(智能体|工作流|编程|提示词|自动化|插件)", re.I),
    "C": re.compile(r"\b(launch|launched|introducing|release|update|app|api|pricing|feature|notebook|studio|plugin|integration|product)\b|(发布|上线|更新|功能|定价|额度|产品|工具)", re.I),
    "D": re.compile(r"(github\.com|arxiv\.org|huggingface\.co|\bopen.?source\b|\bpaper\b|\brepo\b|\bweights\b|开源|论文|仓库|权重|代码)", re.I),
}


def _fmt_local_time(dt_utc: Optional[datetime], tz: timezone) -> str:
    if dt_utc is None:
        return "时间不可得"
    return dt_utc.astimezone(tz).strftime("%m-%d %H:%M UTC+8")


def _extract_json_block(text: str) -> dict[str, Any]:
    s = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if fence:
        s = fence.group(1)
    else:
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end > start:
            s = s[start : end + 1]
    return json.loads(s)


def _clean_text_snippet(text: str, limit: int = 120) -> str:
    no_urls = re.sub(r"https?://\S+", "", text or "")
    cleaned = " ".join(no_urls.split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _call_llm(system_prompt: str, user_prompt: str, cfg: dict[str, Any]) -> dict[str, Any]:
    provider = str(cfg.get("provider") or "openai_compatible").strip().lower()
    base_url = str(cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    api_key = str(cfg.get("api_key") or "").strip()
    model = str(cfg.get("model") or "gpt-4.1").strip()
    temperature = float(cfg.get("temperature", 0.2))
    max_tokens = int(cfg.get("max_tokens", 8192))
    timeout = int(cfg.get("timeout_seconds", 120))

    if provider == "anthropic":
        if base_url.endswith("/messages"):
            url = base_url
        elif re.search(r"/v\d+$", base_url):
            url = base_url + "/messages"
        else:
            url = base_url + "/v1/messages"
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "User-Agent": "ai-daily-radar/1.0",
        }
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = [b.get("text", "") for b in (data.get("content") or []) if isinstance(b, dict) and b.get("type") == "text"]
        return _extract_json_block("\n".join(parts))

    if base_url.endswith("/chat/completions"):
        url = base_url
    elif re.search(r"/v\d+$", base_url):
        url = base_url + "/chat/completions"
    else:
        url = base_url + "/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "ai-daily-radar/1.0",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            payload.pop("response_format", None)
            req2 = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req2, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        else:
            raise
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return _extract_json_block(content)


def _prepare_candidate_pool(
    candidates: list[dict[str, Any]],
    tz: timezone,
    max_pool: int = 75,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    dedup: dict[str, dict[str, Any]] = {}
    for c in candidates:
        tid = str(c.get("id") or "")
        if not tid:
            continue
        if tid not in dedup or (c.get("source_label") == "List 精选" and dedup[tid].get("source_label") != "List 精选"):
            dedup[tid] = c

    def _score(p: dict[str, Any]) -> float:
        m = p.get("metrics") or {}
        eng = float((m.get("likes") or 0) + (m.get("reposts") or 0) * 2 + (m.get("replies") or 0))
        if p.get("source_label") == "破圈上升":
            eng += 300.0
        if p.get("has_hardcore_link"):
            eng += 150.0
        if p.get("is_recent_boost"):
            eng += 80.0
        if p.get("is_article"):
            eng += 120.0
        return eng

    ordered = sorted(dedup.values(), key=_score, reverse=True)[:max_pool]
    by_cid: dict[str, dict[str, Any]] = {}
    enriched: list[dict[str, Any]] = []
    for idx, p in enumerate(ordered, 1):
        cid = f"C{idx}"
        copy_p = dict(p)
        copy_p["cid"] = cid
        copy_p["posted_at"] = _fmt_local_time(p.get("created_at_dt"), tz)
        by_cid[cid] = copy_p
        enriched.append(copy_p)
    return enriched, by_cid


def _build_llm_prompts(
    pool: list[dict[str, Any]],
    site_cfg: dict[str, Any],
    llm_cfg: dict[str, Any],
    cutoff_str: str,
) -> tuple[str, str]:
    top_n = int(site_cfg.get("top_n") or 30)
    bq_min = int(site_cfg.get("breakout_quota_min") or 5)
    bq_max = int(site_cfg.get("breakout_quota_max") or 8)
    persona = str(llm_cfg.get("action_persona") or "AI 开发者与内容创作者")

    system_prompt = (
        "你是「AI 热帖雷达 · 24h」的高级 AI 行业趋势编辑与策展研究员。\n"
        "你的任务是从给定的 24 小时真实抓取候选池（编号 C1..Ck）中，严格剥离噪音与重复搬运，"
        "输出两层高度可核验的中文结构化 JSON：第一层是精选热帖清单（selected），"
        "第二层是完全基于入选清单的「24h 事件与机会地图」（sections A–F）。\n\n"
        "【硬筛选门槛】\n"
        "1. 必须与 AI 强相关（模型与推理、Agent与工作流、工具与产品、开源与论文、AI编程/多模态、算力芯片、监管安全、行业大厂动作）。\n"
        "2. 至少包含一项可核对细节（版本号、仓库/论文、基准数据、价格/配额、工作流步骤、官方发布事实）。剔除纯玩梗、表情包、币圈喊单、无依据情绪发泄和纯互动水帖。\n"
        "3. 事件级去重：同一独立事件原则上只保留 1 条最强一手帖；仅当存在显著增量的独立实测、复现方案或有力反驳时，额外保留最多 1 条并用 related_cids 关联。\n"
        "4. 一手溯源优先：不要让二手搬运号顶替同事件官方/作者一手帖。\n"
        "5. 信源层级 source_tier 必须严格从以下三选一：\"官方/作者一手\" | \"独立实测/反驳\" | \"二手整理\"。\n"
        "6. 软门槛放宽：浏览量不足 1 万或不可得，但属于近 6h 新帖爬坡或带代码/论文的高干货一手帖允许入选，并在 relax 注明原因（如 \"新帖爬坡\" / \"高干货一手\" / \"浏览量不可得\"），正常达标填 null。\n"
        f"7. 名额控制：最多选 {top_n} 条；在有合格破圈候选时，保留 {bq_min}–{bq_max} 条 source_label 为「破圈上升」的帖子。\n"
        "8. 绝对真实与证据闭环：严禁编造任何未出现在候选原文中的数字、版本或结论；sections(A–F) 中每条结论必须用 cids 引用 selected 里真实入选的 cid；对未经官方确认或二手转述的说法必须在文中写明「（作者自述）」或「（转述，待核实）」。\n"
        "9. 只输出合法的 JSON 对象，不要附加任何 markdown 解释文字。"
    )

    compact_candidates = []
    for p in pool:
        m = p.get("metrics") or {}
        entry = {
            "cid": p["cid"],
            "source_label": p.get("source_label"),
            "author": p.get("author"),
            "author_name": p.get("author_name"),
            "posted_at": p.get("posted_at"),
            "likes": m.get("likes"),
            "reposts": m.get("reposts"),
            "replies": m.get("replies"),
            "views": m.get("views"),
            "is_recent_6h": bool(p.get("is_recent_boost")),
            "has_hardcore_link": bool(p.get("has_hardcore_link")),
            "is_article": bool(p.get("is_article")),
            "breakout_origin": p.get("breakout_origin"),
            "verified_note": p.get("verified_note") or None,
            "smart_followers_note": p.get("smart_followers_note") or None,
            "text": (p.get("text") or "")[:900],
            "quote": ((p.get("quote") or {}).get("author") + ": " + (p.get("quote") or {}).get("text", "")[:260])
            if isinstance(p.get("quote"), dict) and p["quote"].get("text")
            else None,
            "external_urls": (p.get("external_urls") or [])[:3],
        }
        compact_candidates.append(entry)

    schema_hint = {
        "observation": "不超过 25 字的今日趋势一句话观察",
        "omitted_note": "简述被去重或因非 AI / 纯水帖 / 无来源而被剔除的代表性候选（1-2句中文）",
        "selected": [
            {
                "cid": "C1",
                "source_tier": "官方/作者一手",
                "category": ["A"],
                "summary": "20-35字高密度中文一句话摘要",
                "info_point": "1-2句写清最关键可核对细节（版本号/指标/价格/限制/背书，二手需注明转述待核实）",
                "relax": None,
                "thread": False,
                "related_cids": [],
            }
        ],
        "sections": {
            "A": {"title": "模型与推理", "paras": [{"text": "事件主题：具体进展与区分官方自述/实测（中文）", "cids": ["C1"]}]},
            "B": {"title": "Agent 与工作流", "paras": []},
            "C": {"title": "工具与产品更新", "paras": []},
            "D": {"title": "开源与论文", "paras": []},
            "E": {"title": "新叙事追踪", "paras": [{"text": "主线名：发生了什么 + 下一步盯：...", "cids": ["C1"]}]},
            "F": {"title": "行动清单", "paras": [{"text": f"面向「{persona}」的今日可执行动作或选题核实建议", "cids": ["C1"]}]},
        },
    }

    user_prompt = (
        f"统计截止时间：{cutoff_str}\n"
        f"行动清单（F 板块）目标角色：{persona}\n"
        f"请严格按如下 JSON 结构返回（若某板块今日无对应入选帖，paras 给空数组 []）：\n"
        + json.dumps(schema_hint, ensure_ascii=False, indent=2)
        + "\n\n以下是本次 24h 真实抓取的候选池：\n"
        + json.dumps(compact_candidates, ensure_ascii=False)
    )
    return system_prompt, user_prompt


def _curate_without_llm(
    pool: list[dict[str, Any]],
    site_cfg: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    top_n = int(site_cfg.get("top_n") or 30)
    bq_max = int(site_cfg.get("breakout_quota_max") or 8)

    ai_list = []
    ai_breakout = []
    omitted_authors: list[str] = []

    for p in pool:
        combined_text = (p.get("text") or "") + " " + ((p.get("quote") or {}).get("text") or "")
        author_lower = str(p.get("author") or "").lower()
        is_ai = bool(
            AI_KEYWORDS_RE.search(combined_text)
            or author_lower in OFFICIAL_ACCOUNTS
            or p.get("has_hardcore_link")
            or p.get("source_label") == "破圈上升"
        )
        if not is_ai or len(combined_text.strip()) < 12:
            if author_lower and len(omitted_authors) < 8:
                omitted_authors.append("@" + p["author"])
            continue
        if p.get("source_label") == "破圈上升":
            ai_breakout.append(p)
        else:
            ai_list.append(p)

    chosen = ai_breakout[:bq_max] + ai_list[: max(0, top_n - min(len(ai_breakout), bq_max))]
    chosen = chosen[:top_n]

    selected_entries = []
    sec_buckets: dict[str, list[dict[str, Any]]] = {k: [] for k in ("A", "B", "C", "D", "E", "F")}

    for p in chosen:
        author = str(p.get("author") or "")
        author_l = author.lower()
        text = p.get("text") or ""
        if author_l in OFFICIAL_ACCOUNTS or p.get("has_hardcore_link"):
            tier = "官方/作者一手"
        elif BENCHMARK_RE.search(text):
            tier = "独立实测/反驳"
        else:
            tier = "二手整理"

        cats = [k for k, pat in CAT_PATTERNS.items() if pat.search(text)]
        if not cats:
            cats = ["E"]
        cats = cats[:2]

        snippet = _clean_text_snippet(text, limit=56)
        summary = f"{p.get('author_name') or author}：{snippet}" if snippet else f"@{author} 发布 AI 动态"

        info_parts = []
        full_snippet = _clean_text_snippet(text, limit=160)
        if full_snippet and full_snippet != snippet:
            info_parts.append(full_snippet)
        if p.get("breakout_origin"):
            info_parts.append(str(p["breakout_origin"]))
        if p.get("smart_followers_note"):
            info_parts.append(str(p["smart_followers_note"]))
        if p.get("verified_note"):
            info_parts.append(str(p["verified_note"]))
        if not info_parts:
            info_parts.append("来源：x-post-reader 真实抓取（规则模式摘要，配置 LLM_API_KEY 后将启用大模型深度提炼）。")

        views = (p.get("metrics") or {}).get("views")
        relax = None
        if views is None:
            relax = "浏览量不可得"
        elif views < 10000:
            if p.get("is_recent_boost"):
                relax = "近6h新帖爬坡"
            elif p.get("has_hardcore_link"):
                relax = "含一手外链"

        selected_entries.append(
            {
                "cid": p["cid"],
                "source_tier": tier,
                "category": cats,
                "summary": summary,
                "info_point": "；".join(info_parts),
                "relax": relax,
                "thread": bool(p.get("is_article")),
                "related_cids": [],
            }
        )

        primary_cat = cats[0]
        if len(sec_buckets[primary_cat]) < 4:
            sec_buckets[primary_cat].append({"text": f"@{author}：{snippet}", "cids": [p["cid"]]})

    # Populate F (Action Checklist) from top hardcoded/official/highest-engagement posts
    for p in chosen[:4]:
        snippet = _clean_text_snippet(p.get("text") or "", limit=44)
        prefix = "核验外链与实操" if p.get("has_hardcore_link") else "优先查看一手动态"
        sec_buckets["F"].append({"text": f"{prefix}：@{p['author']}（{snippet}）", "cids": [p["cid"]]})

    obs_authors = "、".join((p.get("author_name") or p["author"]) for p in chosen[:2])
    observation = f"24h 共捕获 {len(chosen)} 条动态，焦点含 {obs_authors}" if chosen else "过去 24 小时社区平静"
    if len(observation) > 28:
        observation = observation[:27] + "…"

    omitted_note = (
        f"当前处于规则预览模式（{reason}）；已过滤非 AI 或过短动态"
        + (f"（如 {', '.join(omitted_authors)} 等）" if omitted_authors else "")
        + "。配置 LLM_API_KEY 后将自动启用大模型事件聚类、深度摘要与机会地图。"
    )

    sections = {k: {"title": SECTION_TITLES[k], "paras": sec_buckets[k]} for k in ("A", "B", "C", "D", "E", "F")}
    return {
        "observation": observation,
        "omitted_note": omitted_note,
        "selected": selected_entries,
        "sections": sections,
        "_curation_mode": "rule_fallback",
    }


def curate_and_assemble(
    candidates: list[dict[str, Any]],
    cfg: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
    collected_at_utc: datetime,
    coverage_parts: dict[str, str],
    date_str: str,
    tz: timezone,
) -> dict[str, Any]:
    site_cfg = cfg.get("site") or {}
    llm_cfg = cfg.get("llm") or {}

    pool, by_cid = _prepare_candidate_pool(candidates, tz=tz, max_pool=75)
    cutoff_str = window_end.astimezone(tz).strftime("%Y-%m-%d %H:%M UTC+8")
    window_str = (
        window_start.astimezone(tz).strftime("%Y-%m-%d %H:%M")
        + " – "
        + window_end.astimezone(tz).strftime("%Y-%m-%d %H:%M UTC+8")
    )

    curated: Optional[dict[str, Any]] = None
    curation_mode = "llm"

    if not pool:
        curated = {
            "observation": "过去 24 小时社区平静",
            "omitted_note": "窗口内未抓到候选帖子。",
            "selected": [],
            "sections": {k: {"title": SECTION_TITLES[k], "paras": []} for k in ("A", "B", "C", "D", "E", "F")},
        }
        curation_mode = "empty"
    elif llm_cfg.get("enabled", True) and str(llm_cfg.get("api_key") or "").strip():
        sys_p, usr_p = _build_llm_prompts(pool, site_cfg, llm_cfg, cutoff_str)
        try:
            curated = _call_llm(sys_p, usr_p, llm_cfg)
            print(f"[Curator] LLM curation succeeded via {llm_cfg.get('provider')} ({llm_cfg.get('model')})")
        except Exception as exc:
            print(f"[Curator] LLM call failed ({exc})")
            if not llm_cfg.get("fallback_without_llm", True):
                raise
            curated = _curate_without_llm(pool, site_cfg, reason=f"LLM 调用异常：{exc}")
            curation_mode = "rule_fallback"
    else:
        print("[Curator] LLM_API_KEY not configured, using deterministic rule-based preview curation.")
        curated = _curate_without_llm(pool, site_cfg, reason="未配置 LLM_API_KEY")
        curation_mode = "rule_fallback"

    # Ground LLM/fallback selections strictly onto real scraped posts
    valid_tiers = {"官方/作者一手", "独立实测/反驳", "二手整理"}
    grounded_items: list[dict[str, Any]] = []
    seen_cids: set[str] = set()

    for sel in curated.get("selected") or []:
        if not isinstance(sel, dict):
            continue
        cid = str(sel.get("cid") or "").strip()
        raw = by_cid.get(cid)
        if not raw or cid in seen_cids:
            continue
        seen_cids.add(cid)
        m = raw.get("metrics") or {}
        likes = int(m.get("likes") or 0)
        reposts = int(m.get("reposts") or 0)
        replies = int(m.get("replies") or 0)
        views = m.get("views")
        engagement = likes + reposts + replies

        tier = str(sel.get("source_tier") or "二手整理").strip()
        if tier not in valid_tiers:
            tier = "二手整理"
        cats = [c for c in (sel.get("category") or []) if c in ("A", "B", "C", "D", "E")]
        if not cats:
            cats = ["E"]

        grounded_items.append(
            {
                "_cid": cid,
                "_related_cids": [str(rc) for rc in (sel.get("related_cids") or [])],
                "id": raw["id"],
                "source_label": raw.get("source_label") or "List 精选",
                "source_tier": tier,
                "category": cats,
                "summary": str(sel.get("summary") or _clean_text_snippet(raw.get("text") or "", 56)).strip(),
                "info_point": str(sel.get("info_point") or "").strip(),
                "verified_link": bool(raw.get("verified_link")),
                "verified_note": str(raw.get("verified_note") or ""),
                "relax": sel.get("relax") if sel.get("relax") else None,
                "author": raw["author"],
                "author_name": raw.get("author_name") or raw["author"],
                "created_at_utc": raw.get("created_at_utc") or "",
                "posted_at": raw.get("posted_at") or "",
                "metrics": {
                    "likes": likes,
                    "reposts": reposts,
                    "replies": replies,
                    "views": views,
                },
                "engagement": engagement,
                "url": raw["url"],
                "thread": bool(sel.get("thread") or raw.get("is_article")),
            }
        )

    # Sort deterministically by total engagement descending, then likes descending
    grounded_items.sort(key=lambda it: (it["engagement"], it["metrics"]["likes"]), reverse=True)
    top_n = int(site_cfg.get("top_n") or 30)
    grounded_items = grounded_items[:top_n]

    cid_to_rank: dict[str, int] = {}
    cid_to_url: dict[str, str] = {}
    for rank_idx, it in enumerate(grounded_items, 1):
        it["rank"] = rank_idx
        cid_to_rank[it["_cid"]] = rank_idx
        cid_to_url[it["_cid"]] = it["url"]

    for it in grounded_items:
        rel_ranks = []
        for rc in it["_related_cids"]:
            r = cid_to_rank.get(rc)
            if r and r != it["rank"] and r not in rel_ranks:
                rel_ranks.append(r)
        it["related_to"] = sorted(rel_ranks)
        it.pop("_cid", None)
        it.pop("_related_cids", None)

    # Build grounded sections A-F (strictly closed evidence loop)
    raw_sections = curated.get("sections") or {}
    final_sections: dict[str, dict[str, Any]] = {}
    for key in ("A", "B", "C", "D", "E", "F"):
        sec_in = raw_sections.get(key) or {}
        paras_out = []
        for p_in in sec_in.get("paras") or []:
            if not isinstance(p_in, dict):
                continue
            txt = str(p_in.get("text") or "").strip()
            if not txt:
                continue
            refs: list[int] = []
            links: list[str] = []
            for rc in p_in.get("cids") or []:
                rc_s = str(rc).strip()
                if rc_s in cid_to_rank and cid_to_rank[rc_s] not in refs:
                    refs.append(cid_to_rank[rc_s])
                    links.append(cid_to_url[rc_s])
            if refs:
                paras_out.append({"text": txt, "refs": refs, "links": links})
        final_sections[key] = {
            "title": str(sec_in.get("title") or SECTION_TITLES[key]),
            "paras": paras_out,
        }

    # Exact mechanical stats
    max_likes = 0
    max_likes_rank: Optional[int] = None
    max_views: Any = "浏览量不可得"
    max_views_rank: Optional[int] = None
    max_views_num = -1

    for it in grounded_items:
        lk = it["metrics"]["likes"]
        if lk >= max_likes:
            max_likes = lk
            max_likes_rank = it["rank"]
        vw = it["metrics"].get("views")
        if isinstance(vw, int) and vw > max_views_num:
            max_views_num = vw
            max_views = vw
            max_views_rank = it["rank"]

    breakout_count = sum(1 for it in grounded_items if it["source_label"] == "破圈上升")
    list_count = len(grounded_items) - breakout_count

    coverage = {
        "list": coverage_parts.get("list") or "",
        "xhunt": coverage_parts.get("xhunt") or "",
        "credits": coverage_parts.get("credits") or "",
        "external_pages": coverage_parts.get("external_pages") or "",
        "omitted": str(curated.get("omitted_note") or "").strip(),
    }

    return {
        "meta": {
            "date": date_str,
            "title": site_cfg.get("title") or "AI 热帖雷达",
            "subtitle": site_cfg.get("subtitle") or "X 精选池 24h + XHunt 破圈",
            "collected_at_utc": collected_at_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cutoff": cutoff_str,
            "window": window_str,
            "window_start_utc": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "window_end_utc": window_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sort_rule": "按总互动数（赞+转+评）降序；所有互动指标与链接均取自本次 x-post-reader 真实抓取，指标不可得时如实标注，不做估算。",
            "curation_mode": curation_mode,
            "coverage": coverage,
            "max_likes": max_likes,
            "max_likes_rank": max_likes_rank,
            "max_views": max_views,
            "max_views_rank": max_views_rank,
            "observation": str(curated.get("observation") or "过去 24 小时 AI 社区动态").strip(),
            "counts": {
                "total": len(grounded_items),
                "breakout": breakout_count,
                "list": list_count,
            },
            "empty_note": None if grounded_items else "今日 24 小时内暂无达标的高互动 AI 帖子，社区比较平静。",
        },
        "items": grounded_items,
        "sections": final_sections,
    }
