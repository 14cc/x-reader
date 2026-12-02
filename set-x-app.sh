#!/bin/bash
# 在自己电脑上运行：读入 X App 的 Client ID / Secret（Secret 不显示、不进 shell 历史），
# 经 ssh 标准输入写进服务器上的 .env，然后重启服务。服务器地址写在 deploy.env 里。
cd "$(dirname "$0")"
[ -f deploy.env ] || { echo "先复制 deploy.env.example 为 deploy.env 并填上服务器"; exit 1; }
. ./deploy.env
DEPLOY_DIR=${DEPLOY_DIR:-/opt/x-reader}
read -rp "粘贴 Client ID，然后回车: " id
read -rsp "粘贴 Client Secret（不显示），然后回车: " sec
echo
if [ -z "$id" ] || [ -z "$sec" ]; then
  echo "没有输入完整，什么都没改"
  exit 1
fi
printf '%s\n%s\n' "$id" "$sec" | ssh "$DEPLOY_HOST" "
  read -r id; read -r sec
  f='$DEPLOY_DIR/.env'
  touch \$f
  grep -q '^X_CLIENT_ID=' \$f && sed -i \"s|^X_CLIENT_ID=.*|X_CLIENT_ID=\$id|\" \$f || echo \"X_CLIENT_ID=\$id\" >> \$f
  grep -q '^X_CLIENT_SECRET=' \$f && sed -i \"s|^X_CLIENT_SECRET=.*|X_CLIENT_SECRET=\$sec|\" \$f || echo \"X_CLIENT_SECRET=\$sec\" >> \$f
  chmod 600 \$f && systemctl restart x-reader && echo '已保存并重启。打开 ${PUBLIC_URL:-你的网址} 点「连接 X 账号」'" \
  || echo "连接 $DEPLOY_HOST 失败，没有保存。再运行一次这个脚本就行"
