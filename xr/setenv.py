"""往 .env 里写一个值，输入时不显示、不进 shell 历史：python -m xr.setenv X_CLIENT_SECRET

给人在终端里自己运行用。AI 助手不要替用户输入密钥，也不要让用户把密钥贴到对话里。
"""
import getpass
import os
import sys

from .config import ENV_FILE, ENV_KEYS

SECRET = {"X_CLIENT_SECRET", "OPENROUTER_API_KEY", "APP_PASSWORD"}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ENV_KEYS:
        print("用法：python -m xr.setenv <变量名>\n可选：" + " ".join(ENV_KEYS))
        sys.exit(2)
    key = sys.argv[1]
    if key in SECRET:
        val = getpass.getpass(f"粘贴 {key}（不显示），然后回车: ").strip()
    else:
        val = input(f"输入 {key}，然后回车: ").strip()
    if not val or "\n" in val:
        print("没有输入，什么都没改")
        sys.exit(1)
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    out, done = [], False
    for ln in lines:
        if ln.split("=", 1)[0].strip() == key:
            if not done:
                out.append(f"{key}={val}")
                done = True
        else:
            out.append(ln)
    if not done:
        out.append(f"{key}={val}")
    tmp = ENV_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, ENV_FILE)
    os.chmod(ENV_FILE, 0o600)
    print(f"已写入 {ENV_FILE} 的 {key}" + ("（值已隐藏）" if key in SECRET else f" = {val}"))


if __name__ == "__main__":
    main()
