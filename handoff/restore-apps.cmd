@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

rem ============================================================
rem  换机：从 GitHub Release 拉取三个软件的压缩包并解压
rem  用法：双击本文件，或在 cmd 里执行  restore-apps.cmd
rem  需要：GitHub Token（私有仓库）。可先 set GH_TOKEN=...
rem ============================================================

set REPO=wsnjn/WeChatDataAnalysis-main-tqx
set REL=485944562
set API=https://api.github.com/repos/%REPO%/releases/%REL%/assets

if "%GH_TOKEN%"=="" (
  set /p GH_TOKEN=Paste GitHub token: 
)
if "%GH_TOKEN%"=="" (
  echo [错误] 没有 token，无法下载私有仓库附件。
  pause & exit /b 1
)

set OUT=%~dp0_apps
if not exist "%OUT%" mkdir "%OUT%"

echo.
echo === 1/3 艾可云 4.1.8 ===
curl.exe -L --fail --retry 3 -H "Authorization: Bearer %GH_TOKEN%" -H "Accept: application/octet-stream" -o "%OUT%\aikeyun-4.1.8.zip" "https://api.github.com/repos/%REPO%/releases/assets/894436374"

echo.
echo === 2/3 Google Chrome 158.0.8127.109 ===
curl.exe -L --fail --retry 3 -H "Authorization: Bearer %GH_TOKEN%" -H "Accept: application/octet-stream" -o "%OUT%\Chrome-158.0.8127.109.zip" "https://api.github.com/repos/%REPO%/releases/assets/894440606"

echo.
echo === 3/3 DeepSeek Harness 0.2.0-rc.2 ===
curl.exe -L --fail --retry 3 -H "Authorization: Bearer %GH_TOKEN%" -H "Accept: application/octet-stream" -o "%OUT%\DeepSeekHarness-0.2.0-rc.2.zip" "https://api.github.com/repos/%REPO%/releases/assets/894454008"

echo.
echo === 解压（Chrome 需要管理员权限）===
tar.exe -xf "%OUT%\aikeyun-4.1.8.zip" -C "D:\"
tar.exe -xf "%OUT%\Chrome-158.0.8127.109.zip" -C "C:\Program Files\Google\Chrome"
tar.exe -xf "%OUT%\DeepSeekHarness-0.2.0-rc.2.zip" -C "D:\"

echo.
echo 完成：D:\艾可云 、C:\Program Files\Google\Chrome\Application 、D:\DeepSeek Harness
echo 可运行 handoff\install-shortcuts.ps1 恢复桌面快捷方式（含编辑器）
pause
