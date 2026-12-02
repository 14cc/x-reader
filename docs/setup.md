# 接入与部署

本文档分四部分：

1. 准备 X API（必需）
2. 准备 OpenRouter（可选，用于 AI 整理和翻译）
3. 本地运行
4. 部署到服务器（systemd + Caddy）

最后是常用命令和排错。

需要的环境：Python 3.10 或更新版本（作者用的是 3.11），一台能访问 api.x.com 的机器。只在自己电脑上用也可以，但电脑关机时就不会同步。

---

## 1. X API：建 App，拿 Client ID / Secret

x-reader 用的是 X 官方 API v2 和 OAuth 2.0 用户授权（PKCE）。读收藏夹必须由你本人授权，所以每个人都要用自己的开发者 App。

1. 打开 <https://console.x.com>，用你的 X 账号登录开发者后台。
2. **开通按用量付费（pay-per-use）并充值**。读收藏、查作者都按条计费，价格见[成本说明](cost.md)。建议同时设置一个**消费上限**，防止意外多扣。
3. **新建一个 App**，在它的 *User authentication settings* 里开启 OAuth 2.0：
   - **App type**：选 *Web App, Automated App or Bot*（机密客户端，会有 Client Secret）。
   - **App permissions**：*Read* 就够了。
   - **Callback URI / Redirect URL**：填 `你的网址/auth/callback`。
     - 本地运行填 `http://localhost:8092/auth/callback`。
     - 部署到服务器填 `https://x.example.com/auth/callback`。
     - 这个地址必须和 `.env` 里 `PUBLIC_URL` 拼出来的**完全一致**，包括 http 还是 https、有没有端口、末尾有没有斜杠。
   - **Website URL**：随便填一个你的网址。
4. 保存后，在 *Keys and tokens* 里找到 **OAuth 2.0 Client ID 和 Client Secret**。注意不是 API Key / Bearer Token。
   - Secret 只显示一次，请马上保存。
   - Secret 不要发到聊天里，也不要提交到 git。

程序申请的权限范围是 `tweet.read users.read bookmark.read offline.access`。其中 `offline.access` 用来拿 refresh token，这样不用每两小时重新登录一次。

### 用到的 X 接口

| 接口 | 用途 | 什么时候调用 |
|---|---|---|
| `GET /2/users/me` | 拿到你的用户 ID | 登录后一次 |
| `GET /2/users/:id/bookmarks` | 读收藏，带上引用推文、图片和长文的附加数据 | 每次同步 |
| `GET /2/users?ids=` | 查作者资料（名字、头像、简介） | 每个新作者一次，之后用缓存 |
| `GET /2/tweets?ids=` | 补拉 X 长文的全文和插图 | 收藏里的长文缺正文时 |

几点说明：

- **字段改名**：X 在 2026 年把一些字段改了名，比如 `tweet.fields` 改成 `post.fields`、`note_tweet` 改成 `note_post`。`xr/xapi.py` 会先用新名字，被拒绝时自动换回旧名字。
- **只能拿到最近 800 条**：X 文档写明收藏接口最多只返回最近的 800 条收藏，更早的通过 API 拿不到。
- **每页不能要 100 条**：实测每页要 100 条时，X 会少给几条，而且不给「下一页」的 token，翻不了页。所以程序翻页时每页只要 20 条。条数一样，费用不变。

## 2. OpenRouter：AI 标题、摘要、标签、翻译（可选）

1. 在 <https://openrouter.ai> 注册、充值，然后建一个 API key。
2. 把 key 填到 `.env` 的 `OPENROUTER_API_KEY`。
3. 默认模型是 `anthropic/claude-haiku-5.5`，便宜够用，费用见[成本说明](cost.md)。想换模型就改 `MODEL_TAG`，填 OpenRouter 上的模型 ID。

注意：Anthropic 的模型在部分地区不提供服务，例如中国大陆和香港。服务器在这些地区时，OpenRouter 会返回错误，请换其他地区的服务器，或者换成其他模型。

不填 key 也能用。程序照样同步和保存，只是没有 AI 标题、摘要、分类和翻译，所有收藏都会归到兜底标签。

## 3. 本地运行

```bash
git clone https://github.com/14cc/x-reader.git
cd x-reader
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env
```

编辑 `.env`：

```ini
X_CLIENT_ID=你的 Client ID
X_CLIENT_SECRET=你的 Client Secret
OPENROUTER_API_KEY=sk-or-...        # 可选
PUBLIC_URL=http://localhost:8092    # 必须和 X App 里的回调地址对应
```

启动：

```bash
./venv/bin/python -m xr.main
```

密钥也可以用 `./venv/bin/python -m xr.setenv X_CLIENT_SECRET` 写入（输入时不显示，不进 shell 历史）。

打开 <http://localhost:8092>，点「连接 X 账号」，在 X 页面上点同意。回到网页后，程序会自动开始第一次同步。

第一次同步默认会拉下 X 给的全部收藏，最多 800 条，大约 $1 / 100 条。想先少拉一点，就在连接之前在 `.env` 里设 `FIRST_SYNC_MAX=200`。

- 第一次同步会把 X 给的收藏都拉下来。
- 下载图片、抓外链、AI 分类和翻译在后台陆续进行，几百条大概要十几分钟。

所有数据都在 `data/` 目录：

| 文件 | 内容 |
|---|---|
| `x-reader.db` | 收藏、笔记、标注、费用记录（SQLite） |
| `media/` | 图片和头像 |
| `token.json` | X 的登录凭据，请妥善保管 |

备份时把整个 `data/` 拷走就行。

### 只看界面效果（不连 X）

```bash
XR_DATA=/tmp/xr-test ./venv/bin/python -m dev.seed
XR_DATA=/tmp/xr-test XR_DEV_NOSYNC=1 X_CLIENT_ID=dev ./venv/bin/python -m xr.main
```

## 4. 部署到服务器

以 Debian/Ubuntu 和 root 用户为例，代码放在 `/opt/x-reader`。

### 4.1 装代码和依赖

```bash
git clone https://github.com/14cc/x-reader.git /opt/x-reader
cd /opt/x-reader
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env
# 编辑 .env：填 key，并把 PUBLIC_URL 改成 https://x.example.com
```

### 4.2 systemd 服务

```bash
cp x-reader.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now x-reader
journalctl -u x-reader -f      # 看日志
```

`x-reader.service` 里的路径默认是 `/opt/x-reader`，放在别处就一起改掉。服务的内存上限设成了 300M，实际占用一般不到 100M。

### 4.3 HTTPS 和登录保护（Caddy）

程序默认只监听 `127.0.0.1:8092`，由 Caddy 负责 HTTPS 和登录。先把域名的 A 记录指向服务器。如果用 Cloudflare，记录先设成「仅 DNS」（灰云），方便 Caddy 申请证书。

生成密码哈希：

```bash
caddy hash-password
```

`/etc/caddy/Caddyfile`：

```caddy
x.example.com {
    basic_auth {
        me <上一步生成的哈希>
    }
    reverse_proxy 127.0.0.1:8092
}
```

然后：

```bash
systemctl reload caddy
```

不用 Caddy 的话，也可以在 `.env` 里设置 `APP_USER` 和 `APP_PASSWORD`，由程序自己要求登录。但这样仍然需要用 Nginx 等反向代理加上 HTTPS，否则密码会明文传输。

再建议一层：用 fail2ban 监控反向代理日志里的 401，屡次输错密码就封 IP。

### 4.4 从自己电脑一键更新

```bash
cp deploy.env.example deploy.env    # 填 DEPLOY_HOST（ssh 别名或 user@host）和 DEPLOY_DIR
./deploy.sh                          # rsync 代码并重启，不会动服务器上的 data/ 和 .env
./set-x-app.sh                       # 可选：交互式输入 Client ID/Secret，经 ssh 写进服务器的 .env
```

`set-x-app.sh` 用隐藏输入读取 Secret，Secret 不会出现在屏幕上，也不会进 shell 历史。

## 配置项（.env）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `X_CLIENT_ID` / `X_CLIENT_SECRET` | — | X App 的 OAuth 2.0 凭据 |
| `OPENROUTER_API_KEY` | — | 不填就关闭 AI 功能 |
| `MODEL_TAG` | `anthropic/claude-haiku-5.5` | 分类和翻译用的模型 |
| `BIND` / `PORT` | `127.0.0.1` / `8092` | 监听地址 |
| `PUBLIC_URL` | `http://localhost:8092` | 对外地址，X 登录回调用它拼出来 |
| `SYNC_MINUTES` | `15` | 多少分钟检查一次新收藏（最少 5） |
| `FIRST_SYNC_MAX` | 全部（最多 800） | 第一次同步最多拉多少条，用来控制首次费用；更早的以后用 `xr.backfill` 补 |
| `APP_USER` / `APP_PASSWORD` | `admin` / — | 内置登录，留空就不启用 |

## 常用命令

在服务器上的代码目录里运行。

```bash
# 补拉更早的收藏（最多看最近 300 条；不写数字就是 800）。先停服务，免得两边同时刷新 X 凭据
systemctl stop x-reader && ./venv/bin/python -m xr.backfill 300; systemctl start x-reader

# 改了 tags.json 之后，让 AI 把所有收藏重新起标题、摘要、打标签（约 $0.02 / 100 条）
./venv/bin/python -m xr.retag
```

补拉进来的旧收藏会排在现有收藏后面，不会打乱「最新收藏」的顺序。

### 自定义分类（tags.json）

```json
{
  "fallback": "待确认",
  "groups": [
    {"name": "交易", "tags": [
      {"name": "套利", "desc": "价差套利、跨交易所套利、MEV、对冲"},
      {"name": "交易心法", "desc": "心态、耐心、纪律、交易感悟"}
    ]},
    {"name": "其他", "tags": [{"name": "待确认", "desc": "看不出讲什么"}]}
  ]
}
```

- `desc` 会原样告诉 AI 这个标签管哪些内容，写得越具体，分得越准。
- `fallback` 是兜底标签，AI 实在看不出讲什么时才用。

## 排错

| 现象 | 原因和办法 |
|---|---|
| 点「连接 X 账号」后 X 报错 *redirect_uri* 不匹配 | X App 里的 Callback URI 和 `PUBLIC_URL/auth/callback` 不一致 |
| 同步报 401 / 需要重新登录 | refresh token 失效（比如在 X 上撤销了授权），重新点「连接 X 账号」 |
| 同步报 402 / 403 / 额度相关错误 | 开发者账号余额不足或到了消费上限，去 console.x.com 看 Usage |
| 收藏只拿到 100 条左右 | 旧版本每页要 100 条，X 不给下一页。更新代码后运行 `xr.backfill` |
| AI 一直失败 | 看日志里 OpenRouter 的报错：key 错误、余额不足，或者服务器所在地区不支持这个模型 |
| 外链文章没有正文 | 有些网站禁止抓取，或者正文要靠 JS 渲染，这种只保留标题和链接 |
| 同时运行 backfill 和服务后被要求重新登录 | 两个进程同时刷新了 X 凭据。按上面的命令先停服务再跑 backfill |
