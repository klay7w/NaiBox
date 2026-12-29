#!/bin/sh
# Optional first-run setup for the extracted Linux desktop package.
set -eu
cd "$(dirname "$0")"
driver=./_internal/playwright/driver
if [ -r /etc/os-release ] && ( . /etc/os-release; [ "$ID:$VERSION_ID" = ubuntu:20.04 ] ); then
    # Playwright omits Focal from its download table. The same Linux x64 Chromium runs here.
    export PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu22.04-x64
fi
"$driver/node" "$driver/package/cli.js" install --no-shell chromium
unset PLAYWRIGHT_HOST_PLATFORM_OVERRIDE
./NaiBox --smoke-test
printf '%s\n' '浏览器和面板检查通过。运行 ./NaiBox 即可启动。'
