#!/bin/sh
# Optional first-run setup for the extracted Linux desktop package.
set -eu
cd "$(dirname "$0")"
driver=./_internal/playwright/driver
"$driver/node" "$driver/package/cli.js" install --no-shell chromium
./NaiBox --smoke-test
printf '%s\n' '浏览器和面板检查通过。运行 ./NaiBox 即可启动。'
