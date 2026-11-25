# 首次安装：检查环境 -> 装 Python 依赖 -> 装前端/桌面依赖 -> 建桌面快捷方式
# 编码：UTF-8 with BOM（Windows PowerShell 5.1 需要 BOM 才能正确读中文）
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Info($msg) { Write-Host "[安装] $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "[安装] $msg" -ForegroundColor Green }
function Fail($msg) { Write-Host "[安装] 失败：$msg" -ForegroundColor Red; Read-Host "按回车退出"; exit 1 }

Info "项目目录：$root"

# ---------- 1. Python ----------
$py = $null
foreach ($candidate in @('py', 'python')) {
  $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
  if ($cmd) { $py = $cmd.Source; break }
}
if (-not $py) {
  Fail "没有找到 Python。请先安装 Python 3.12（安装时勾选 Add Python to PATH），再重新运行本脚本。"
}
$pyVer = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
if ($LASTEXITCODE -ne 0) { Fail "Python 无法运行：$py" }
$parts = $pyVer.Split('.')
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 11)) {
  Fail "Python 版本过低（$pyVer），需要 3.11 或更高。"
}
Ok "Python $pyVer"

# ---------- 2. uv ----------
& $py -m uv --version *> $null
if ($LASTEXITCODE -ne 0) {
  Info "未检测到 uv，正在用 pip 安装…"
  & $py -m pip install --user --quiet uv
  & $py -m uv --version *> $null
  if ($LASTEXITCODE -ne 0) { Fail "uv 安装失败。请手动执行：$py -m pip install uv" }
}
Ok ("uv " + (& $py -m uv --version))

# ---------- 3. Node / npm ----------
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) { Fail "没有找到 Node.js。请安装 Node.js 20 或更高版本后重试。" }
$nodeVer = (& node --version).TrimStart('v')
$nodeMajor = [int]($nodeVer.Split('.')[0])
if ($nodeMajor -lt 18) { Fail "Node.js 版本过低（$nodeVer），需要 18 或更高。" }
Ok "Node $nodeVer"
$npmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue)
if (-not $npmCmd) { $npmCmd = (Get-Command npm -ErrorAction SilentlyContinue) }
if (-not $npmCmd) { Fail "没有找到 npm，请检查 Node.js 安装。" }

# ---------- 4. 后端依赖 ----------
Info "安装后端依赖（uv sync，首次会下载 Python 3.11 与依赖，约几分钟）…"
& $py -m uv sync --no-editable
if ($LASTEXITCODE -ne 0) { Fail "uv sync 失败（检查网络后重试）。" }
Ok "后端依赖就绪"

# ---------- 5. 前端依赖 ----------
Info "安装前端依赖（npm ci）…"
Push-Location (Join-Path $root 'frontend')
& $npmCmd.Source ci --no-audit --no-fund
$frontendExit = $LASTEXITCODE
Pop-Location
if ($frontendExit -ne 0) { Fail "前端 npm ci 失败（检查网络后重试）。" }
Ok "前端依赖就绪"

# ---------- 6. 桌面端依赖 ----------
Info "安装桌面端依赖（npm ci，会下载 Electron，约 100-200MB）…"
Push-Location (Join-Path $root 'desktop')
& $npmCmd.Source ci --no-audit --no-fund
$desktopExit = $LASTEXITCODE
Pop-Location
if ($desktopExit -ne 0) { Fail "桌面端 npm ci 失败（检查网络后重试）。" }

# 新版 npm 默认跳过包的安装脚本，Electron / ffmpeg 需要手动补
Push-Location (Join-Path $root 'desktop')
if (-not (Test-Path 'node_modules\electron\dist\electron.exe')) {
  Info "补下载 Electron 运行时…"
  & node 'node_modules\electron\install.js'
}
if (Test-Path 'node_modules\ffmpeg-static\install.js') {
  & node 'node_modules\ffmpeg-static\install.js' *> $null
}
Pop-Location
if (-not (Test-Path (Join-Path $root 'desktop\node_modules\electron\dist\electron.exe'))) {
  Fail "Electron 运行时缺失（node_modules\electron\dist\electron.exe）。请重跑本脚本，或手动执行：cd desktop; node node_modules\electron\install.js"
}
Ok "桌面端依赖就绪"

# ---------- 7. 桌面快捷方式 ----------
$shortcutScript = Join-Path $root 'shortcut.ps1'
if (Test-Path $shortcutScript) {
  Info "创建桌面快捷方式…"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $shortcutScript
}

Ok "全部完成。以后双击桌面「微信数据分析工具」或运行 start.cmd 启动。"
Read-Host "按回车退出"
