# 恢复桌面快捷方式（新电脑用）
# 用法：在项目根目录执行： powershell -ExecutionPolicy Bypass -File handoff\install-shortcuts.ps1
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $PSScriptRoot 'shortcuts'
$desktop = [Environment]::GetFolderPath('Desktop')

# 1) 直接复制仓库里保存的 .lnk（绝对路径若变化，需手动改目标）
if (Test-Path $src) {
    Get-ChildItem $src -Filter *.lnk | ForEach-Object {
        Copy-Item $_.FullName -Destination (Join-Path $desktop $_.Name) -Force
        Write-Host "复制快捷方式: $($_.Name)"
    }
}

# 2) 若本机项目路径与仓库里不同，重建「微信数据分析工具」快捷方式
$lnk = Join-Path $desktop '微信数据分析工具.lnk'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnk)
$sc.TargetPath = Join-Path $root 'desktop\node_modules\electron\dist\electron.exe'
$sc.Arguments = '.'
$sc.WorkingDirectory = Join-Path $root 'desktop'
$sc.Description = '微信数据分析工具'
$sc.Save()
Write-Host "已重建快捷方式: $lnk -> $($sc.TargetPath)"
