#!/bin/bash
# 把代码同步到服务器并重启（不动服务器上的 data/ 和 .env）。服务器地址写在 deploy.env 里。
# 第一次部署请先按 docs/setup.md 在服务器上建好 venv 和 systemd 服务。
set -e
cd "$(dirname "$0")"
[ -f deploy.env ] || { echo "先复制 deploy.env.example 为 deploy.env 并填上服务器"; exit 1; }
. ./deploy.env
: "${DEPLOY_HOST:?deploy.env 里没写 DEPLOY_HOST}" "${DEPLOY_DIR:=/opt/x-reader}"
rsync -a --no-owner --no-group --delete --exclude data --exclude .env --exclude 'deploy.env*' --exclude venv --exclude '__pycache__' \
  --exclude '*.sh' --exclude dev --exclude .claude --exclude .git --exclude docs \
  ./ "$DEPLOY_HOST:$DEPLOY_DIR/"
ssh "$DEPLOY_HOST" "cd '$DEPLOY_DIR' && ./venv/bin/pip install -q -r requirements.txt && systemctl restart x-reader && sleep 2 && systemctl is-active x-reader"
