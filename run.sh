#!/usr/bin/env bash
# 一键运行：安装依赖并启动工作台（http://127.0.0.1:8000）
set -e
cd "$(dirname "$0")"
python3 -m pip install -q -r requirements.txt
python3 -m app.server
