# x-reader：自己的 X（推特）收藏阅读器

把你在 X 上收藏的推文自动同步到自己的服务器，存成本地数据，用一个干净的网页来读、整理、复盘和做标注。
AI 会给每条收藏起标题、写摘要、分好细类，外文内容自动翻成中文。

> A self-hosted reader for your X (Twitter) bookmarks: syncs via the official X API, stores everything locally
> (text, images, quoted posts, X articles, linked articles), tags and translates with an LLM, and gives you a
> web UI to review, take notes and highlight. Docs are in Chinese.

- 只有一个 Python 进程 + 一个 SQLite 文件，不需要数据库服务，也不需要 Docker
- 数据全在你自己的机器上，X 上的原推删了，这里也还在
- 按用量付费：日常基础费用约每月 $0.2，每条新收藏约 $0.01（主要是 X API），详见[成本说明](docs/cost.md)

## 现在能做什么

### 同步和保存
- **自动同步收藏**：默认每 15 分钟看一次最新收藏，新收藏进「待归纳」。
- **第一次接入**会把 X 允许拿到的收藏都拉下来。X 官方只开放最近 800 条，更早的可以用 `python -m xr.backfill` 补拉。
- **本地保存**这些内容：
  - 推文全文，长推文也不截断
  - 图片和作者头像
  - 引用的推文
  - X 长文（Articles）的标题、正文、封面和插图
  - 推文里外链文章的正文
- 视频只存封面和链接，不下载视频本身。

### AI 整理（可选，需要 OpenRouter key）
- **标题和摘要**：每条收藏有一个不超过 20 字的中文标题，加一两句话的摘要。
- **细分标签**：按 `tags.json` 里的两级分类（大类 → 细分，比如「交易 → 套利 / 交易心法 / 仓位与风控」）自动选 1–3 个。分类可以自己改，改完运行 `python -m xr.retag` 全部重分。
- **自动翻译**：英文、西班牙文、日文等外文的正文、引用和长文会翻成简体中文。阅读时可以在「中文 / 原文」之间切换。
- AI 只看文字，不看图片。

### 复盘和归纳
- **三个状态**：
  - **待归纳**：新收藏都在这里。
  - **已归纳**：读完、写完自己的总结之后标记。
  - **归档**：不需要了，但不删除，随时可以找回来。
- **阅读页分两栏**：左边是推文、长文和外链文章，右边是「我的归纳」笔记栏和标签，两边各自滚动。写笔记的时候原文一直在眼前。
- **笔记自动保存**，标签也可以手动增删。
- **分类和数字联动**：选「待归纳」时，左侧每个分类后面的数字就只算待归纳的。没有内容的分类会变灰，点不进去，不会点进空白页。

### 标注
- **选中文字就出工具栏**：在原文或译文里选中一段，上方会浮出一个工具栏，手机上在选区下方。
- **能做的标注**：
  - **加粗**、<u>下划线</u>
  - 4 种背景高亮（黄、绿、蓝、粉）
  - 5 种字体颜色（红、橙、绿、蓝、紫）
  - 清除、撤销
  - 快捷键 ⌘/Ctrl + B、⌘/Ctrl + U
- **自动保存**：按段落区块存，原文和译文分开记。收藏的原文本身不会被改动。
- **首页卡片显示标注摘录**：标过的句子会列在卡片上，不用点开就能看到自己当时划的重点。

### 浏览
- **卡片布局**：瀑布流排列，不拉伸卡片；滚到底部自动加载更多，不会跳回顶部。
- **搜索**：可以搜正文、摘要、作者、笔记、长文和译文。
- **排序**：最新收藏、最早收藏、发推时间、点赞最多。
- **看图**：图片在页面中间放大查看，可以缩放、拖动，支持滚轮和双指。
- **主题**：11 套配色，浅色 5 套、深色 5 套，另有一套跟随系统。
- **费用面板**：侧边栏实时显示 X API 和 AI 的花费估算。

## 快速开始

```bash
git clone https://github.com/14cc/x-reader.git
cd x-reader
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env      # 填 X_CLIENT_ID / X_CLIENT_SECRET / OPENROUTER_API_KEY
./venv/bin/python -m xr.main
```

打开 <http://localhost:8092>，点「连接 X 账号」。完整步骤，包括在 X 开发者后台建 App、部署到服务器、HTTPS 和登录保护，见 **[接入与部署文档](docs/setup.md)**。

## 文档

| 文档 | 内容 |
|---|---|
| [AGENTS.md](AGENTS.md) | 给 AI 助手看的部署步骤：把仓库链接交给 Claude Code、Codex 等，它会按顺序部署，遇到要你本人操作的步骤会停下来 |
| [docs/setup.md](docs/setup.md) | X API 和 OpenRouter 的接入，本地运行，服务器部署（systemd + Caddy），常用命令，排错 |
| [docs/cost.md](docs/cost.md) | 每一项费用怎么算，一个真实账号的实际账单，怎么省钱 |
| [docs/roadmap.md](docs/roadmap.md) | 后续可以加的功能：Telegram / 邮件日报、复盘提醒、导出到笔记软件等 |

## 目录结构

```
xr/
  main.py      入口：网页 + 定时同步 + 后台任务
  xapi.py      X API：OAuth 2.0 PKCE 登录、读收藏、查作者、查长文
  sync.py      同步：拉收藏、下载图片、抓外链、补长文、调 AI、翻译
  ai.py        AI：标题/摘要/标签、翻译（OpenRouter）
  links.py     外链文章正文提取（trafilatura）
  store.py     SQLite 存储
  web.py       网页后端和 JSON 接口
  backfill.py  补拉更早的收藏
  retag.py     改了分类后全部重新打标签
  static/index.html  整个前端（原生 JS，无构建步骤）
tags.json      分类清单（两级），可以随便改
dev/seed.py    造几条假数据，本地看界面用
```

## 安全说明

- 默认只监听 `127.0.0.1`。要放到公网，请在前面加反向代理和 HTTPS，并开登录保护：反向代理的 basic auth，或者 `.env` 里的 `APP_PASSWORD`。
- 只申请 X 的只读权限：`tweet.read users.read bookmark.read offline.access`。程序不能发推，也不能改你的账号。
- 改数据的请求都要带一个自定义请求头，别的网站没法借你浏览器里的登录状态改你的数据。
- `.env`、`data/` 和 `deploy.env` 都在 `.gitignore` 里，不会被提交。

## License

MIT
