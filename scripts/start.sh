#!/bin/bash
# 本机启动脚本：始终绑定 127.0.0.1，绝不监听公网地址。
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "首次运行：创建虚拟环境并安装依赖…"
  python3 -m venv .venv
  ./.venv/bin/pip install --disable-pip-version-check -r requirements.txt
fi

exec ./.venv/bin/python -m app
