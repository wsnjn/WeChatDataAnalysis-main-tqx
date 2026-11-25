# 停止本工具启动的所有进程（桌面窗口 / 前端 / 后端）
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "[停止] 关闭桌面窗口…" -ForegroundColor Cyan
Get-Process electron -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -like (Join-Path $root 'desktop\*') } |
  ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }

Write-Host "[停止] 关闭前端与后端…" -ForegroundColor Cyan
foreach ($port in 3000, 10392, 10393) {
  $connections = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
  foreach ($connection in $connections) {
    Stop-Process -Id $connection.OwningProcess -Force -ErrorAction SilentlyContinue
  }
}

Get-Process wechatdb_broker -ErrorAction SilentlyContinue | Where-Object { $_.Path -like (Join-Path $root 'src\*') } |
  ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }

Write-Host "[停止] 完成" -ForegroundColor Green
Start-Sleep -Seconds 1
