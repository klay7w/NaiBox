@echo off
setlocal
cd /d "%~dp0..\.." || exit /b 1
if /i "%~1"=="test" goto test
wsl.exe -d Ubuntu --cd "%CD%" -- bash openwrt/tests/launch.sh demo
if errorlevel 1 goto failed
exit /b 0
:test
wsl.exe -d Ubuntu --cd "%CD%" -- bash openwrt/tests/launch.sh test
if errorlevel 1 goto failed
exit /b 0
:failed
echo OpenWrt lab failed. See docs/openwrt.md.
pause
exit /b 1
