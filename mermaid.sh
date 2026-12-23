#!/bin/sh
set -eu
root=$(cd "$(dirname "$0")" && pwd)
export PUPPETEER_EXECUTABLE_PATH=$("$root/.venv/bin/python" -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)')
exec "$root/node_modules/.bin/mmdc" "$@"
