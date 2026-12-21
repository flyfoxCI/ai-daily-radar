# AI 热帖雷达 · 24h（X 精选池 + XHunt MCP 破圈）

每天自动抓取精选 AI KOL 池过去 24 小时的 X（Twitter）原帖，叠加 **List 外溢捕获** 与 **XHunt MCP/REST 破圈榜单**，经外链一跳核验与大模型策展，生成包含「**热帖清单**」与「**24h 事件与机会地图（A–F 证据锚点联动）**」的纯静态网站，并由 **GitHub Actions** 定时自动更新发布。

---

## 目录结构

```text
.
├── config/
│   ├── config.yaml            # 统一配置文件（站点、x-post-reader、XHunt MCP/REST、LLM、外链核验）
│   └── kol_handles.txt        # 精选监控 X 账号池（每行一个 @handle，已预置 48 位高信噪比 AI 账号）
├── radar/
│   ├── config_loader.py       # 加载 .env + config.yaml + 可选 config.local.yaml
│   ├── x_reader.py            # 基于 x-post-reader (FxEmbed/Syndication) 的免登录 24h 并发采集 + List 外溢
│   ├── xhunt_client.py        # XHunt Hosted MCP (Streamable HTTP JSON-RPC) + REST v1 双模客户端
│   ├── verifier.py            # GitHub / arXiv / 官方博客等外链一跳核验
│   ├── curator.py             # LLM 策展（OpenAI 兼容 / Anthropic）+ 证据闭环校验 + 无 Key 规则兜底
│   └── run.py                 # 主入口脚本
├── scripts/
│   ├── trigger_daily.sh       # 外部定时触发脚本（避开 GitHub Actions cron 延迟，准点发起 workflow_dispatch）
│   └── xpost.py               # 独立 x-post-reader 调试 CLI
├── site/
│   ├── index.html             # 纯静态前端主页
│   ├── styles.css             # 样式表
│   ├── app.js                 # 日期切换、双维筛选、双 Tab 切换、#N 证据锚点跳回高亮
│   ├── data-embed.js          # 最近 14 期静态内联包（零后端秒开）
│   └── data/                  # 每日完整存档 YYYY-MM-DD.json + index.json
├── .github/workflows/
│   └── daily-radar.yml        # 由外部定时器准点触发 workflow_dispatch + 非整点 schedule 灾备兜底，数据归档至 radar-data 分支并发布到 GitHub Pages
├── vercel.json                # Vercel 静态目录配置（指向 site/）
├── .env.example               # 本地环境变量模板
└── requirements.txt           # 仅依赖 PyYAML
```

---

## 快速配置

所有运行参数都集中在 [config/config.yaml](config/config.yaml)，敏感密钥通过 `${ENV_VAR}` 自动读取。

### 1. 配置监控名单
编辑 [config/kol_handles.txt](config/kol_handles.txt)，一行一个 `@handle`（支持 `#` 注释）。已预置 48 个高信噪比 AI 官号与一线研究者。

### 2. GitHub Actions Secrets & Variables 配置清单
把本仓库推送到 GitHub 后，进入 **Settings → Secrets and variables → Actions**：

#### Secrets（必填 / 推荐）
| Secret 名称 | 说明 | 获取方式 |
| :--- | :--- | :--- |
| `XHUNT_API_KEY` | XHunt MCP / REST 个人密钥（启用 AI 增速榜、热帖榜与陌生作者 `smart-followers` 背调） | 登录 [mcp.xhunt.ai/account](https://mcp.xhunt.ai/account) 免费创建 |
| `LLM_API_KEY` | 大模型 API Key（用于精选去重、信源分级、摘要和生成 A–F 事件与机会地图） | OpenAI / Gemini / DeepSeek / OpenRouter / Anthropic 等任选 |
| `TINYFISH_API_KEY` | *(可选)* TinyFish Web Agent API Key（用于重点外链的真实浏览器一跳核验与核心事实提取） | 登录 [agent.tinyfish.ai/api-keys](https://agent.tinyfish.ai/api-keys) 创建；不填则自动使用轻量 HTTP 标题/仓库核验 |

#### Variables（按需配置，不填则用 `config/config.yaml` 默认值）
| Variable 名称 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `XHUNT_MODE` | `auto` | `auto`（优先 Hosted MCP，失败自动回退 REST v1）/ `mcp` / `rest` |
| `XHUNT_MCP_URL` | `https://mcp.xhunt.ai/mcp` | XHunt Hosted MCP 地址（如用自建网关可改） |
| `LLM_PROVIDER` | `openai_compatible` | `openai_compatible` 或 `anthropic` |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | 大模型接口 Base URL（兼容 OpenRouter / DeepSeek / Gemini / OneAPI） |
| `LLM_MODEL` | `gpt-4.1` | 使用的模型名（如 `gpt-4.1`、`claude-sonnet-4-5`、`gemini-2.5-pro`、`deepseek-chat`） |

> 若暂未填写 `XHUNT_API_KEY` 或 `LLM_API_KEY`，流水线会自动优雅降级并正常运行，不会报错中断。

---

## 本地运行与预览

```bash
# 1. 安装唯一依赖
pip install -r requirements.txt

# 2. （可选）配置本地密钥
cp .env.example .env
# 编辑 .env 填入 XHUNT_API_KEY 和 LLM_API_KEY

# 3. 执行一次 24h 采集与生成
python3 -m radar.run --config config/config.yaml

# 4. 本地预览静态站（或直接双击打开 site/index.html）
python3 -m http.server 8080 --directory site
```

---

## 上线部署（二选一，均免费）

- **方式 A · Vercel（推荐）**：在 Vercel 导入本 GitHub 仓库即可（根目录 [vercel.json](vercel.json) 已指向 `site/`）。每天 GitHub Actions 自动 commit 最新 `site/data/` 后，Vercel 会秒级自动重新部署。
- **方式 B · GitHub Pages**：进入仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**。工作流 [daily-radar.yml](.github/workflows/daily-radar.yml) 已内置自动发布步骤。
