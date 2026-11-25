# 在桌面创建「微信数据分析工具」快捷方式（指向 start.cmd，图标用项目 logo 生成）
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath('Desktop')
$link = Join-Path $desktop '微信数据分析工具.lnk'

# 生成图标（需要 .venv 里的 Pillow，装完依赖后才有）
$icon = Join-Path $root 'app.ico'
$venvPy = Join-Path $root '.venv\Scripts\python.exe'
$logo = Join-Path $root 'frontend\public\logo.png'
if ((Test-Path -LiteralPath $venvPy) -and (Test-Path -LiteralPath $logo) -and -not (Test-Path -LiteralPath $icon)) {
  & $venvPy -c "import sys; from PIL import Image; Image.open(sys.argv[1]).convert('RGBA').save(sys.argv[2], sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(16,16)])" $logo $icon *> $null
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = Join-Path $root 'start.cmd'
$shortcut.WorkingDirectory = $root
$shortcut.WindowStyle = 7
$shortcut.Description = '一键启动微信数据分析工具（后端 + 前端 + 桌面窗口）'
if (Test-Path -LiteralPath $icon) { $shortcut.IconLocation = "$icon,0" }
$shortcut.Save()

if (Test-Path -LiteralPath $link) {
  Write-Host "[快捷方式] 已创建：$link" -ForegroundColor Green
} else {
  Write-Host "[快捷方式] 创建失败，请手动把 start.cmd 发送到桌面快捷方式。" -ForegroundColor Yellow
}
