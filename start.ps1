# 一键启动：后端(10392) -> 前端(3000) -> 桌面窗口；已在跑的部分自动跳过
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Info($msg) { Write-Host "[启动] $msg" -ForegroundColor Cyan }
function Problem($msg) { Write-Host "[启动] $msg" -ForegroundColor Yellow }

function Test-Http($url, $timeoutSec = 4) {
  try {
    $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $timeoutSec
    return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 400)
  } catch { return $false }
}

# 定位 Python / uv
$py = $null
foreach ($candidate in @('py', 'python')) {
  $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
  if ($cmd) { $py = $cmd.Source; break }
}
if (-not $py) { Problem "找不到 Python，请先运行 install.cmd 完成安装。"; Read-Host "按回车退出"; exit 1 }

$uvExe = (Get-Command uv -ErrorAction SilentlyContinue)
if (-not $uvExe) {
  & $py -m uv --version *> $null
  if ($LASTEXITCODE -ne 0) { Problem "找不到 uv，请先运行 install.cmd 完成安装。"; Read-Host "按回车退出"; exit 1 }
}

# ---------- 后端 ----------
if (Test-Http 'http://127.0.0.1:10392/api/health' 3) {
  Info "后端已在运行（10392）"
} else {
  Info "启动后端（10392）…"
  if ($uvExe) {
    Start-Process -FilePath $uvExe.Source -ArgumentList @('run', '--no-sync', 'main.py') -WorkingDirectory $root -WindowStyle Minimized | Out-Null
  } else {
    Start-Process -FilePath 'powershell' -ArgumentList @('-NoProfile', '-WindowStyle', 'Minimized', '-Command', "& '$py' -m uv run --no-sync main.py") -WorkingDirectory $root -WindowStyle Minimized | Out-Null
  }
  $ready = $false
  for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 1000
    if (Test-Http 'http://127.0.0.1:10392/api/health' 3) { $ready = $true; break }
  }
  if (-not $ready) {
    Problem "后端 90 秒内没有就绪，请看 output\logs 下的日志。"
    Read-Host "按回车退出"; exit 1
  }
  Info "后端就绪"
}

# ---------- 前端 ----------
if (Test-Http 'http://127.0.0.1:3000/api/health' 3) {
  Info "前端已在运行（3000）"
} else {
  $npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue)
  if (-not $npm) { $npm = (Get-Command npm -ErrorAction SilentlyContinue) }
  if (-not $npm) { Problem "找不到 npm，请先运行 install.cmd。"; Read-Host "按回车退出"; exit 1 }
  Info "启动前端（3000，首次编译需要十几秒）…"
  $env:NUXT_HOST = '127.0.0.1'
  $env:NUXT_PORT = '3000'
  $env:WECHAT_TOOL_PORT = '10392'
  Start-Process -FilePath $npm.Source -ArgumentList @('run', 'dev') -WorkingDirectory (Join-Path $root 'frontend') -WindowStyle Minimized | Out-Null
  $ready = $false
  for ($i = 0; $i -lt 180; $i++) {
    Start-Sleep -Milliseconds 1000
    if (Test-Http 'http://127.0.0.1:3000/api/health' 3) { $ready = $true; break }
  }
  if (-not $ready) {
    Problem "前端 3 分钟内没有就绪。"
    Read-Host "按回车退出"; exit 1
  }
  Info "前端就绪"
}

# 关键：/api/health 通只说明代理活着，页面 bundle 可能还没编译完。
# 直接开 Electron 会因首屏 60 秒加载超时而 fatal 退出，所以先把首页请求一次。
Info "预热前端页面（首次编译可能要十几秒到一分钟）…"
$warm = $false
for ($i = 0; $i -lt 6; $i++) {
  if (Test-Http 'http://127.0.0.1:3000/' 120) { $warm = $true; break }
  Start-Sleep -Milliseconds 1500
}
if ($warm) { Info "页面预热完成" } else { Problem "页面预热较慢，仍继续打开窗口（Electron 会自己重试）" }

# ---------- 桌面窗口 ----------
$electron = Join-Path $root 'desktop\node_modules\electron\dist\electron.exe'
if (-not (Test-Path -LiteralPath $electron)) {
  Problem "找不到 Electron 运行时，请先运行 install.cmd。"
  Read-Host "按回车退出"; exit 1
}
$running = Get-Process electron -ErrorAction SilentlyContinue | Where-Object { $_.Path -like (Join-Path $root 'desktop\*') }
if ($running) {
  Info "桌面窗口已在运行"
} else {
  Info "打开桌面窗口…"
  Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
  $env:ELECTRON_START_URL = 'http://127.0.0.1:3000'
  $env:WECHAT_TOOL_PORT = '10393'
  # 窗口后端不要预热连库：否则它的 broker 会一直占着 session.db-wal，
  # 同机的命令行后端（或另一个实例）写库时就会被锁死。
  $env:WECHAT_TOOL_NATIVE_CORE_BACKGROUND_PRIME = '0'
  $env:WCE_NATIVE_CORE_SOURCE_DIR = Join-Path $root 'src\wechat_decrypt_tool\native'
  $env:PYTHONIOENCODING = 'utf-8'
  Start-Process -FilePath $electron -ArgumentList @('.') -WorkingDirectory (Join-Path $root 'desktop') | Out-Null
}

Write-Host ""
Write-Host "界面：http://127.0.0.1:3000    接口文档：http://127.0.0.1:10392/docs" -ForegroundColor Green
Write-Host "关闭：运行 stop.cmd" -ForegroundColor Green
Start-Sleep -Seconds 2
