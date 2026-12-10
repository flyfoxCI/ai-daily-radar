from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from radar.xhunt_client import CJK_RE, is_noise_or_foreign_spam

SECTION_TITLES = {
    "A": "模型与推理",
    "B": "Agent 与工作流",
    "C": "工具与产品更新",
    "D": "开源与论文",
    "E": "新叙事追踪",
    "F": "行动清单 · 博主选题与实操剧本",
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
    "C": re.compile(r"\b(launch|launched|introducing|release|update|app|api|pricing|feature|notebook|studio|plugin|integration|product|quickbooks|comics)\b|(发布|上线|更新|功能|定价|额度|产品|工具|改图|漫画)", re.I),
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


def _post_with_retry(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: int,
    allow_drop_response_format: bool = False,
) -> dict[str, Any]:
    backoff_schedule = [12, 25, 45]
    body_dict = dict(payload)
    last_err = ""

    for attempt in range(4):
        req = urllib.request.Request(
            url,
            data=json.dumps(body_dict).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", "ignore").strip()
            except Exception:
                err_body = ""
            short_err = " ".join(err_body.split())[:320] or str(exc)
            last_err = f"HTTP {exc.code}: {short_err}"

            if exc.code == 400 and allow_drop_response_format and "response_format" in body_dict:
                body_dict.pop("response_format", None)
                continue

            if exc.code == 400 and "max_tokens" in err_body.lower() and int(body_dict.get("max_tokens") or 0) > 8192:
                next_max = max(8192, int(body_dict["max_tokens"]) // 2)
                print(f"[Curator] HTTP 400 max_tokens limit -> stepping down max_tokens to {next_max}")
                body_dict["max_tokens"] = next_max
                continue

            if exc.code in (429, 500, 502, 503, 504, 529) and attempt < 3:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after and str(retry_after).strip().isdigit():
                    wait_s = max(5, min(int(str(retry_after).strip()), 60))
                else:
                    wait_s = backoff_schedule[attempt]
                print(f"[Curator] {last_err[:160]} -> retrying in {wait_s}s (attempt {attempt + 1}/3)...")
                time.sleep(wait_s)
                continue
            raise RuntimeError(last_err) from None
        except Exception as exc:
            last_err = str(exc)
            if attempt < 3:
                wait_s = backoff_schedule[attempt]
                print(f"[Curator] Request error ({last_err[:120]}) -> retrying in {wait_s}s...")
                time.sleep(wait_s)
                continue
            raise RuntimeError(last_err) from None

    raise RuntimeError(last_err or "LLM request failed after retries")


def _call_llm(system_prompt: str, user_prompt: str, cfg: dict[str, Any]) -> dict[str, Any]:
    provider = str(cfg.get("provider") or "openai_compatible").strip().lower()
    base_url = str(cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    api_key = str(cfg.get("api_key") or "").strip()
    model = str(cfg.get("model") or "gpt-4.1").strip()
    temperature = float(cfg.get("temperature", 0.2))
    max_tokens = int(cfg.get("max_tokens", 32768))
    timeout = int(cfg.get("timeout_seconds", 360))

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
            "Connection": "close",
        }
        data = _post_with_retry(url, payload, headers, timeout=timeout, allow_drop_response_format=False)
        content_blocks = data.get("content") or []
        block_types = [b.get("type") for b in content_blocks if isinstance(b, dict)]
        stop_reason = data.get("stop_reason")
        usage = data.get("usage")
        print(f"[Curator] Anthropic response: stop_reason={stop_reason}, blocks={block_types}, usage={usage}")
        parts = [b.get("text", "") for b in content_blocks if isinstance(b, dict) and b.get("type") == "text"]
        joined = "\n".join(parts).strip()
        if not joined:
            raise RuntimeError(
                f"Empty text content from Anthropic (stop_reason={stop_reason}, blocks={block_types}, usage={usage})"
            )
        try:
            return _extract_json_block(joined)
        except Exception as exc:
            preview = joined[:160].replace("\n", " ")
            raise RuntimeError(
                f"Invalid JSON from Anthropic ({exc}; stop_reason={stop_reason}, blocks={block_types}, preview={preview!r})"
            ) from None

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
        "Connection": "close",
    }
    data = _post_with_retry(url, payload, headers, timeout=timeout, allow_drop_response_format=True)
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return _extract_json_block(content)


def _prepare_candidate_pool(
    candidates: list[dict[str, Any]],
    tz: timezone,
    max_pool: int = 64,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    dedup: dict[str, dict[str, Any]] = {}
    for c in candidates:
        tid = str(c.get("id") or "")
        if not tid:
            continue
        if is_noise_or_foreign_spam(c.get("text") or ""):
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

    # Cap per author to max 3 posts in candidate pool so prolific posters don't crowd out others
    ranked_all = sorted(dedup.values(), key=_score, reverse=True)
    capped: list[dict[str, Any]] = []
    author_counts: dict[str, int] = {}
    for p in ranked_all:
        al = str(p.get("author") or "").lower()
        cnt = author_counts.get(al, 0)
        if al and cnt >= 3:
            continue
        if al:
            author_counts[al] = cnt + 1
        capped.append(p)

    # Stratified quotas so Chinese List curators & XHunt cn gems are never drowned out by English viral posts
    list_cn: list[dict[str, Any]] = []
    list_en: list[dict[str, Any]] = []
    bq_cn: list[dict[str, Any]] = []
    bq_en: list[dict[str, Any]] = []

    for p in capped:
        txt = p.get("text") or ""
        is_cn = bool(p.get("breakout_region") == "cn" or len(CJK_RE.findall(txt)) >= 4)
        if p.get("source_label") == "破圈上升":
            (bq_cn if is_cn else bq_en).append(p)
        else:
            (list_cn if is_cn else list_en).append(p)

    q_list_cn = round(max_pool * 0.32)
    q_list_en = round(max_pool * 0.37)
    q_bq_cn = round(max_pool * 0.16)
    q_bq_en = max(0, max_pool - q_list_cn - q_list_en - q_bq_cn)

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()
    for bucket, quota in ((list_cn, q_list_cn), (list_en, q_list_en), (bq_cn, q_bq_cn), (bq_en, q_bq_en)):
        for p in bucket[:quota]:
            if p["id"] not in chosen_ids:
                chosen.append(p)
                chosen_ids.add(p["id"])

    if len(chosen) < max_pool:
        for p in capped:
            if len(chosen) >= max_pool:
                break
            if p["id"] not in chosen_ids:
                chosen.append(p)
                chosen_ids.add(p["id"])

    ordered = sorted(chosen, key=_score, reverse=True)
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
    persona = str(
        llm_cfg.get("action_persona")
        or "面向 AI 小白与非技术人员（职场人、个体创业者、运营、普通创作者）的 AI 科普与 Agent 实操博主"
    )
    profile = llm_cfg.get("creator_profile") or {}
    audience = str(
        profile.get("audience")
        or "完全不懂代码的小白与非技术职场人：怕掉队焦虑、听不懂极客黑话、想知道新 AI 工具和 Agent 怎么帮自己省时间干活"
    )
    selection_focus = profile.get("selection_focus") or [
        "普通人今天零代码就能直接打开试用的 AI 新工具、新功能与免费额度变化",
        "能帮非技术人看懂『Agent 不是陪聊而是替人干活』的真实工作流、技能说明书（Skill）与防踩坑经验",
        "容易出圈引发大众好奇或恐慌的 AI 大事件（适合做说人话、破焦虑的通俗解读）",
    ]
    focus_lines = "\n".join(f"  - {item}" for item in selection_focus)

    system_prompt = (
        "你是资深 AI 科普主编，专门服务这位博主：\n"
        f"- 博主定位：{persona}\n"
        f"- 粉丝画像：{audience}\n"
        "- 选材重心：\n"
        f"{focus_lines}\n\n"
        "你的工作是从 24 小时真实抓取候选池（C1..Ck）中，为这位博主产出「选什么 + 怎么说人话 + 今天做什么选题与行动」的纯 JSON 日报。\n\n"
        "【一、选帖与去重铁律（选什么）】\n"
        f"1. 精选最多 {top_n} 条高价值 AI 动态；在有合格破圈候选时保留 {bq_min}–{bq_max} 条「破圈上升」。\n"
        "2. 严格同事件合并去重：同一新闻/爆料/发布，多家资讯号或转述号（如 Spectator Index、Polymarket、WatcherGuru）只准留 1 条最强源（优先官方/作者一手），其余在 omitted_note 里一句话说明；仅当有独立实测、避坑或有力反驳时额外保留 1 条并用 related_cids 关联。\n"
        "3. 优先保留对非技术人有体感的新工具/新功能/免费额度、能讲透 Agent 怎么干活的案例、以及大众会讨论的热点大事件；果断剔除纯玩梗、币圈喊单、无证据情绪帖，以及对普通人毫无体感的极客琐碎微调。\n"
        "4. 信源层级 source_tier 严格三选一：\"官方/作者一手\" | \"独立实测/反驳\" | \"二手整理\"。\n"
        "5. 软门槛放宽：浏览量不足 1 万或不可得但属于近 6h 新帖或带一手代码/外链允许入选，并在 relax 标明简短原因，否则为 null。\n\n"
        "【二、板块归类与人话表达铁律（怎么写）】\n"
        "1. 全文必须地道中文，严禁直接粘贴或截断英文原推文！\n"
        "2. summary（20–38字）：一句话说清「谁发布了什么 / 跟普通人有什么关系」。\n"
        "3. info_point（1–2句）：写清可核对的事实（功能、谁能用、价格/额度、外链核验结果；二手转述必须写明「转述，待核实」）。首次出现极客黑话（如 Agent Harness、MCP、Skill、量化、KV Cache）必须顺带半句非技术人秒懂的生活比喻（例：Skill 即「可反复调用的 AI 做事说明书」，Harness 即「给 AI 助理定的防跑偏工作规矩」）。\n"
        "4. A–E 板块精准归类（允许跨板块多标签，如 [\"A\", \"C\"] 或 [\"B\", \"C\"]）：\n"
        "   - 凡涉及面向用户/创作者的新工具、新功能入口、产品更新、创意玩法（如功能广场、SVG 矢量出图、漫画生成、修音、办公套件内置 AI、额度/权限/密码安全变化），category 必须包含 \"C\" 且必须在 sections.C（工具与产品更新）写出扎实聚合段落！严禁把工具与产品更新全部塞进 A 或 B 导致 C 板块空白。\n"
        "   - 凡涉及 GitHub 开源项目、开源模型权重、arXiv 论文或行业数据报告，category 必须包含 \"D\" 并在 sections.D（开源与论文）写出聚合段落。\n\n"
        "【三、F 行动清单（核心交付，必须极度扎实、直接可照着拍视频/写图文）】\n"
        "严禁出现「值得关注 XX」「优先查看一手动态」「建议了解 XX」这类空洞套话！\n"
        "sections.F.paras 必须输出 6–7 条具体可执行的博主选题与行动剧本，每条必须以以下 4 个标签之一开头，且严格绑定真实入选 cids（强烈鼓励把同主题的多个帖子如「官方发布 + 创作者实测 + 跨界玩法」串在同一条行动里绑定多个 cids，让单条选题立即可拍）：\n"
        "1. 【零代码实测选题】（2 条）：写清今天立刻打开哪个新工具/功能去测 + 设计一个非技术人 3 秒看懂的日常/职场对比演示场景 + 给出具体抓痛点的标题切口（如有额度/免费限制顺带提醒整理成小白省钱表）。\n"
        "2. 【Agent 通俗科普】（2 条）：挑今天最值得讲的 Agent 玩法/案例/反模式/数据报告，写清怎么翻译成小白听得懂的生活比喻（把「Agent 替人干活」讲透）+ 教粉丝今天就能照抄的一个具体动作或防跑偏规矩。\n"
        "3. 【热点破焦虑解读】（1 条）：针对今天最容易在大众圈刷屏的 AI 大事件/大厂警告，指出先去核对哪份一手原文防被营销号带偏 + 用什么不贩卖恐慌的科普视角切入 + 结尾给普通人哪条可落地的安全/使用底线。\n"
        "4. 【避坑先别拍】（1–2 条）：明确点名今天榜上哪几条虽然热闹，但属于「只有二手转述缺一手源」「纯极客底层跑分小白无体感」或「还没开放普通人网页入口」，直接建议今天先别花时间拍/写，放进观察夹等正式开放再测。\n\n"
        "【四、证据闭环与输出效率】\n"
        "严禁编造候选原文里没有的数据、版本或链接；sections(A–F) 中每条的 cids 必须全部来自 selected 里真实入选的 cid。若模型支持内部思考（thinking），请将思考控制在精炼大纲级别（快速完成去重与分类映射即可，切勿在思考块中逐条默写长草稿），确保留足 token 输出完整合法的 JSON。只输出合法 JSON，不加任何额外说明文字。"
    )

    # Ultra-compact plain-text candidate lines (~7k tokens for 55 posts, avoiding TPM 429)
    cand_lines = []
    for p in pool:
        m = p.get("metrics") or {}
        text_clean = _clean_text_snippet(p.get("text") or "", limit=420)
        q_str = ""
        if isinstance(p.get("quote"), dict) and p["quote"].get("text"):
            q_str = f" | 引用@{p['quote'].get('author')}:{_clean_text_snippet(p['quote']['text'], 160)}"
        extras = []
        if p.get("breakout_origin"):
            extras.append(f"破圈={p['breakout_origin']}")
        if p.get("smart_followers_note"):
            extras.append(str(p["smart_followers_note"]))
        if p.get("verified_note"):
            extras.append(str(p["verified_note"]))
        if p.get("is_recent_boost"):
            extras.append("近6h新帖")
        if p.get("has_hardcore_link"):
            extras.append("含外链=" + ",".join((p.get("external_urls") or [])[:2]))
        extra_str = (" | " + " | ".join(extras)) if extras else ""
        views_s = str(m.get("views")) if m.get("views") is not None else "不可得"
        line = (
            f"[{p['cid']}] {p.get('source_label')} | @{p.get('author')}({p.get('author_name')}) | {p.get('posted_at')} | "
            f"赞{m.get('likes')} 转{m.get('reposts')} 评{m.get('replies')} 览{views_s}{extra_str} | 正文:{text_clean}{q_str}"
        )
        cand_lines.append(line)

    schema_example = (
        '{\n'
        '  "observation": "不超过25字的今日AI圈趋势一句话观察",\n'
        '  "omitted_note": "1-2句说明哪些同类转述被去重合并、哪些非AI或纯极客水帖被剔除",\n'
        '  "selected": [\n'
        '    {\n'
        '      "cid": "C1",\n'
        '      "source_tier": "官方/作者一手",\n'
        '      "category": ["C"],\n'
        '      "summary": "20-38字地道中文摘要，点明跟普通人/AI学习者的关系",\n'
        '      "info_point": "1-2句可核对细节+极客词人话解释（二手必须写明转述待核实）",\n'
        '      "relax": null,\n'
        '      "thread": false,\n'
        '      "related_cids": []\n'
        '    }\n'
        '  ],\n'
        '  "sections": {\n'
        '    "A": {"title": "模型与推理", "paras": [{"text": "主题：进展与普通人可感知的变化（区分官方自述/转述）", "cids": ["C1"]}]},\n'
        '    "B": {"title": "Agent 与工作流", "paras": []},\n'
        '    "C": {"title": "工具与产品更新", "paras": []},\n'
        '    "D": {"title": "开源与论文", "paras": []},\n'
        '    "E": {"title": "新叙事追踪", "paras": [{"text": "主线：发生了什么 + 对普通人的影响 + 下一步盯：...", "cids": ["C1"]}]},\n'
        '    "F": {"title": "行动清单 · 博主选题与实操剧本", "paras": [\n'
        '      {"text": "【零代码实测选题】测 XX 新功能：拿「具体职场/生活场景」做前后对比演示，标题切口《...》，顺带整理免费/付费额度表。", "cids": ["C1"]},\n'
        '      {"text": "【Agent 通俗科普】把 XX 概念翻译成「生活比喻」，教非技术粉丝照抄具体哪一步操作。", "cids": ["C2"]},\n'
        '      {"text": "【热点破焦虑解读】先核对 XX 一手原文，用不贩卖焦虑的角度讲清普通人用 AI 助理该守住哪条底线。", "cids": ["C3"]},\n'
        '      {"text": "【避坑先别拍】XX 目前只有二手转述或纯极客底层跑分、无小白体验入口，今天先别花时间做，等放出在线 Demo 再测。", "cids": ["C4"]}\n'
        '    ]}\n'
        '  }\n'
        '}'
    )

    user_prompt = (
        f"统计截止时间：{cutoff_str}\n"
        f"请严格按下面 JSON 结构返回（若 A–E 某板块无入选帖，paras 留空 []；F 板块必须输出 5–7 条高质量博主行动剧本）：\n"
        f"{schema_example}\n\n"
        f"候选池（共 {len(cand_lines)} 条）：\n" + "\n".join(cand_lines)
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
    seen_topic_keys: set[str] = set()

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

        # Basic headline-prefix dedup for breaking-news aggregators in fallback mode
        norm_words = re.findall(r"[a-z0-9\u4e00-\u9fff]{3,}", combined_text.lower())
        topic_sig = " ".join(norm_words[:6])
        if topic_sig and topic_sig in seen_topic_keys and author_lower not in OFFICIAL_ACCOUNTS:
            if len(omitted_authors) < 8:
                omitted_authors.append("@" + p["author"] + "(同事件去重)")
            continue
        if topic_sig:
            seen_topic_keys.add(topic_sig)

        if p.get("source_label") == "破圈上升":
            ai_breakout.append(p)
        else:
            ai_list.append(p)

    chosen = ai_breakout[:bq_max] + ai_list[: max(0, top_n - min(len(ai_breakout), bq_max))]
    chosen = chosen[:top_n]

    selected_entries = []
    sec_buckets: dict[str, list[dict[str, Any]]] = {k: [] for k in ("A", "B", "C", "D", "E", "F")}

    tool_cands: list[dict[str, Any]] = []
    agent_cands: list[dict[str, Any]] = []
    hot_cands: list[dict[str, Any]] = []
    skip_cands: list[dict[str, Any]] = []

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

        ext_urls_joined = " ".join(p.get("external_urls") or []).lower()
        is_arxiv_paper = "arxiv.org" in ext_urls_joined
        cats = [k for k, pat in CAT_PATTERNS.items() if pat.search(text + " " + ext_urls_joined)]
        if is_arxiv_paper:
            cats = ["D"] + [c for c in cats if c not in ("D", "C")]
        if not cats:
            cats = ["E"]
        cats = cats[:2]

        if "C" in cats and not is_arxiv_paper and tier == "官方/作者一手":
            tool_cands.append(p)
        elif "B" in cats:
            agent_cands.append(p)
        elif tier == "二手整理":
            skip_cands.append(p)
        else:
            hot_cands.append(p)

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
            info_parts.append("来源：x-post-reader 真实抓取（规则降级摘要，大模型恢复后将自动生成中文深度解读）。")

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

        for cat in cats:
            if len(sec_buckets[cat]) < 5:
                sec_buckets[cat].append({"text": f"@{author}：{snippet}", "cids": [p["cid"]]})

    # Structured blogger fallback for F (even if LLM hits outage)
    if tool_cands:
        t0 = tool_cands[0]
        sec_buckets["F"].append(
            {
                "text": f"【零代码实测选题】优先体验 @{t0['author']} 的一手新产品/功能更新，找一个非技术人日常办公小场景录 60 秒前后对比演示（原文：{_clean_text_snippet(t0.get('text') or '', 42)}）。",
                "cids": [t0["cid"]],
            }
        )
    if agent_cands:
        a0 = agent_cands[0]
        sec_buckets["F"].append(
            {
                "text": f"【Agent 通俗科普】拆解 @{a0['author']} 的 Agent 工作流动态，把技术术语翻成「AI 怎么替人干活」的大白话步骤，给小白提炼一条可照抄的做法（原文：{_clean_text_snippet(a0.get('text') or '', 42)}）。",
                "cids": [a0["cid"]],
            }
        )
    if hot_cands:
        h0 = hot_cands[0]
        sec_buckets["F"].append(
            {
                "text": f"【热点破焦虑解读】围绕今日高互动动态 @{h0['author']}，先核对一手原文背景，再用不贩卖焦虑的通俗口径给粉丝讲清真实影响（原文：{_clean_text_snippet(h0.get('text') or '', 42)}）。",
                "cids": [h0["cid"]],
            }
        )
    if skip_cands:
        sk = skip_cands[:2]
        names = "、".join("@" + x["author"] for x in sk)
        sec_buckets["F"].append(
            {
                "text": f"【避坑先别拍】{names} 等为二手整理/转述帖，动笔前先核对官方一手出处与普通人可用入口，暂不建议盲目跟风。",
                "cids": [x["cid"] for x in sk],
            }
        )

    obs_authors = "、".join((p.get("author_name") or p["author"]) for p in chosen[:2])
    observation = f"24h 共捕获 {len(chosen)} 条动态，焦点含 {obs_authors}" if chosen else "过去 24 小时社区平静"
    if len(observation) > 28:
        observation = observation[:27] + "…"

    omitted_note = (
        f"当前处于规则降级模式（{reason}）；已过滤非 AI 或重复转述动态"
        + (f"（如 {', '.join(omitted_authors)} 等）" if omitted_authors else "")
        + "。"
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

    pool, by_cid = _prepare_candidate_pool(candidates, tz=tz, max_pool=64)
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
        except Exception as first_exc:
            print(f"[Curator] LLM call failed on {len(pool)} candidates ({first_exc}); retrying with compact 38-candidate pool...")
            compact_pool, compact_by_cid = _prepare_candidate_pool(candidates, tz=tz, max_pool=38)
            sys_p2, usr_p2 = _build_llm_prompts(compact_pool, site_cfg, llm_cfg, cutoff_str)
            try:
                curated = _call_llm(sys_p2, usr_p2, llm_cfg)
                pool, by_cid = compact_pool, compact_by_cid
                print(f"[Curator] LLM compact retry succeeded via {llm_cfg.get('provider')} ({llm_cfg.get('model')})")
            except Exception as exc:
                print(f"[Curator] LLM compact retry failed ({exc})")
                if not llm_cfg.get("fallback_without_llm", True):
                    raise
                curated = _curate_without_llm(pool, site_cfg, reason=f"LLM 调用异常：{exc}")
                curation_mode = "rule_fallback"
    else:
        print("[Curator] LLM_API_KEY not configured, using deterministic rule-based preview curation.")
        curated = _curate_without_llm(pool, site_cfg, reason="未配置 LLM_API_KEY")
        curation_mode = "rule_fallback"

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
