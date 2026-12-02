# AGENTS.md：给 AI 助手的部署和开发说明

用户把这个仓库交给你（Claude Code、Codex、Cursor 等 AI 助手），通常是想让你帮他把 x-reader 部署起来。下面是你要遵守的规则和执行顺序。面向人的完整文档在 [docs/setup.md](docs/setup.md)，遇到这里没写的细节去那里查。

请用用户使用的语言和他交流。

## 规则（先读）

1. **不要索要密钥。** 不要让用户把 X Client Secret、OpenRouter key 或密码贴到对话里，也不要替他输入。需要填密钥时，让用户自己在终端运行 `./venv/bin/python -m xr.setenv <变量名>`（输入时不显示），或者自己编辑 `.env`。
2. **不要打印密钥。** 不要 `cat .env`，也不要把 `token.json` 或 `.env` 的内容输出到对话里。要检查配置，只看变量名或「有没有值」：

   ```bash
   grep -o '^[A-Z_]*=.' .env
   ```

3. **不要提交私密文件。** `.env`、`data/` 和 `deploy.env` 永远不进 git。
4. **不要把服务裸露在公网。** 不要把 `BIND` 改成 `0.0.0.0` 或公网 IP，除非同时设置了 `APP_PASSWORD`，并且前面有 HTTPS。默认做法是只监听 `127.0.0.1`，由 Caddy 反代并加上 basic auth。
5. **花钱的操作先问。** 以下操作会产生 X API 费用，执行前先告诉用户大概要花多少，等他同意（单价见 [docs/cost.md](docs/cost.md)）：
   - `xr.backfill`：约 $1–1.3 / 100 条
   - `xr.retag`：约 $0.02 / 100 条
   - 第一次同步：大约 $1 / 100 条收藏，大头是新作者 $0.01 / 人。用户点「连接 X 账号」后就会自动开始，所以要在那之前问，条数用 `FIRST_SYNC_MAX` 限制
6. **人工步骤要停下来。** 下面标了 **【用户】** 的步骤只能由用户本人完成，比如登录网站、付款、点授权。到这些步骤时，把要做的事一条条说清楚，然后等他回复「好了」再继续。不要尝试自动化这些步骤。
7. **改系统配置前先说。** 改 Caddy、防火墙、DNS 之前，先说明要改什么，并备份原文件。如果服务器上已经有 Caddy、Nginx 或别的服务，不要覆盖它们的配置，只追加 x-reader 自己的站点块。

## 部署顺序

先问用户三件事：
- 部署在哪：服务器还是本机？
- 有没有域名？
- 服务器上是否已经有 Caddy 或 Nginx？

下面以「Debian/Ubuntu 服务器 + 域名 + Caddy」为例。只在本机用的话，跳过第 5 步和域名，`PUBLIC_URL` 用 `http://localhost:8092`。

### 1. 检查环境

```bash
python3 --version          # 需要 3.10+
python3 -m venv --help >/dev/null || apt install -y python3-venv
curl -sI https://api.x.com | head -1     # 能访问 X API
```

如果要用 AI 功能，还要注意服务器所在地区：Anthropic 的模型在中国大陆和香港不可用。服务器在这些地区时，要提醒用户换地区，或者把 `MODEL_TAG` 换成其他模型。

### 2. 装代码

```bash
git clone https://github.com/14cc/x-reader.git /opt/x-reader
cd /opt/x-reader
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env
```

非密钥的值可以由你直接写进 `.env`：`PUBLIC_URL`、`BIND`、`PORT`、`SYNC_MINUTES`。有域名时 `PUBLIC_URL=https://<域名>`，不要带末尾斜杠。

### 3. 【用户】在 X 开发者后台建 App

把下面这段发给用户，`<PUBLIC_URL>` 换成实际值：

> 1. 打开 https://console.x.com，用你的 X 账号登录。
> 2. 开通按用量付费（pay-per-use）并充值，建议同时设一个消费上限，比如 $10。
> 3. 新建一个 App，在它的 User authentication settings 里开启 OAuth 2.0：
>    - App type 选 **Web App, Automated App or Bot**
>    - 权限选 **Read**
>    - Callback URI 填 **`<PUBLIC_URL>/auth/callback`**
>    - Website URL 随便填一个网址
> 4. 保存后，在 Keys and tokens 里找到 **OAuth 2.0 Client ID 和 Client Secret**，不是 API Key。
> 5. 在服务器上运行下面两条命令，按提示粘贴（输入时不显示）：
>    `cd /opt/x-reader && ./venv/bin/python -m xr.setenv X_CLIENT_ID`
>    `./venv/bin/python -m xr.setenv X_CLIENT_SECRET`

等用户说好了，再检查：

```bash
grep -c '^X_CLIENT_ID=.' .env
grep -c '^X_CLIENT_SECRET=.' .env
```

两条都应该输出 `1`。

### 4. 【用户】OpenRouter key（可选）

如果用户想要 AI 标题、分类和翻译，请他做这几步：
- 在 https://openrouter.ai 注册、充值，然后建一个 key。
- 在服务器上运行 `./venv/bin/python -m xr.setenv OPENROUTER_API_KEY`，按提示粘贴。

不要 AI 功能就跳过这一步。

### 5. systemd 和 Caddy

```bash
cp x-reader.service /etc/systemd/system/     # 路径不是 /opt/x-reader 时，先改文件里的路径
systemctl daemon-reload && systemctl enable --now x-reader
```

**【用户】域名解析**：请用户把域名的 A 记录指向服务器 IP。如果用 Cloudflare，先设成「仅 DNS」（灰云）。然后用下面的命令确认解析已经生效：

```bash
dig +short <域名>
```

**登录密码**：请用户自己运行 `caddy hash-password`，输入密码后得到一个哈希值。这个哈希值不是密码本身，可以由你写进配置。

在 Caddyfile 里追加下面的站点块，不要覆盖已有内容：

```caddy
<域名> {
    basic_auth {
        <用户名> <哈希>
    }
    reverse_proxy 127.0.0.1:8092
}
```

然后检查配置并重新加载：

```bash
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
```

服务器上没有 Caddy、用的是 Nginx 时，配置等价的反代、HTTPS 和 basic auth。也可以在 `.env` 里设 `APP_PASSWORD`，由程序自己要求登录，这个值同样由用户用 `xr.setenv` 填写。

### 6. 检查服务

```bash
systemctl is-active x-reader                     # active
journalctl -u x-reader -n 20 --no-pager          # 应该有「网页已启动 http://127.0.0.1:8092（X 未连接，AI 开/关）」
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8092/   # 200，设了 APP_PASSWORD 时是 401
curl -s -o /dev/null -w '%{http_code}\n' https://<域名>/          # 401，说明 Caddy 的登录生效了
```

### 7. 【用户】连接 X 账号

**连接之前先问费用**：连上之后会立刻开始第一次同步，默认拉 X 给的全部收藏（最多 800 条，约 $1 / 100 条，大头是新作者）。先问用户收藏大概有多少、想先拉多少。如果要限制条数，就在 `.env` 里写 `FIRST_SYNC_MAX=<条数>`，然后 `systemctl restart x-reader`。更早的收藏以后可以用 `xr.backfill` 补。

请用户在浏览器里打开 `<PUBLIC_URL>`，输入 Caddy 的用户名和密码，点「连接 X 账号」，在 X 页面上点同意。

用户确认之后，检查日志：

```bash
journalctl -u x-reader -n 30 --no-pager | grep -E '已连接 X 账号|同步完成|同步失败|X 登录失败'
```

看到「已连接 X 账号」和「同步完成，新收藏 N 条」就是部署成功了。接下来几分钟到十几分钟里，后台会陆续下载图片、抓外链、做 AI 分类和翻译。

### 8. 收尾

告诉用户这几件事：
- 侧边栏有费用估算，实际账单以 console.x.com 的 Usage 页面为准。
- X 最多给最近 800 条收藏。第一次同步没拉完的话，以后可以用 `xr.backfill` 补，补之前先问用户，费用见 [docs/cost.md](docs/cost.md)。
- `tags.json` 是原作者按交易方向定的分类。用户想要自己的分类时，帮他改 `tags.json`，然后运行 `./venv/bin/python -m xr.retag`。这一步会花一点钱，先问用户。
- 备份就是把 `data/` 整个拷走。

## 常见问题怎么查

| 现象 | 去哪看 / 怎么办 |
|---|---|
| X 授权页报 redirect_uri 不匹配 | X App 的 Callback URI 必须和 `PUBLIC_URL` + `/auth/callback` 完全一致；改完 `.env` 要 `systemctl restart x-reader` |
| 同步失败 401 | 让用户重新点「连接 X 账号」 |
| 同步失败 402/403、额度、credits | X 开发者账号余额不足或到了消费上限，请用户去 console.x.com 处理 |
| AI 处理失败 | 看 `journalctl` 里 OpenRouter 的报错：key 错误、余额不足、地区不支持 |
| 只同步到 100 条左右 | 这是旧版本的问题，当前代码翻页时每页 20 条。先问用户是否补拉，同意后运行 `systemctl stop x-reader && ./venv/bin/python -m xr.backfill; systemctl start x-reader` |
| 运行 backfill 或 retag 之后被要求重新登录 | 两个进程同时刷新了 X 凭据。以后先停服务再运行 backfill |

接口状态可以在服务器本机查。设了 `APP_PASSWORD` 的话，要加 `-u 用户名:密码`，密码让用户自己输入，你不要输：

```bash
curl -s http://127.0.0.1:8092/api/status | python3 -m json.tool | grep -E '"(x_configured|x_connected|ai|last_error|last_sync)"'
```

## 改代码时

- **结构**：
  - 后端是 Python aiohttp + SQLite，入口在 `xr/main.py`。
  - 前端只有一个文件 `xr/static/index.html`，原生 JS，没有构建步骤。
  - 各模块的作用见 README 的「目录结构」。
- **数据库**：`xr/store.py` 启动时会自动加缺少的列。新字段照这个方式加，不要删列，也不要改已有列的含义。
- **X API**：
  - 按条计费。新增接口调用前，先确认会不会产生费用，并用 `store.charge()` 记账。
  - 每页不要超过 20 条，原因见 `sync.py` 里 `_pull` 的说明。
- **本地看界面**，不连 X、不花钱：

  ```bash
  XR_DATA=/tmp/xr-test ./venv/bin/python -m dev.seed
  XR_DATA=/tmp/xr-test XR_DEV_NOSYNC=1 X_CLIENT_ID=dev PORT=8093 ./venv/bin/python -m xr.main
  ```

- **部署更新**：在自己电脑上用 `./deploy.sh`，服务器地址写在 `deploy.env` 里。它会 rsync 代码并重启，不会动服务器上的 `data/` 和 `.env`。
