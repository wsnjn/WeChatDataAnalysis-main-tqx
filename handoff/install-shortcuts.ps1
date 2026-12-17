# 恢复桌面快捷方式（新电脑用）
# 用法：在项目根目录执行： powershell -ExecutionPolicy Bypass -File handoff\install-shortcuts.ps1
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $PSScriptRoot 'shortcuts'
$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell

# 1) 直接复制仓库里保存的 .lnk（绝对路径若变化，按本机路径重建目标）
if (Test-Path $src) {
    Get-ChildItem $src -Filter *.lnk | ForEach-Object {
        Copy-Item $_.FullName -Destination (Join-Path $desktop $_.Name) -Force
        Write-Host "复制快捷方式: $($_.Name)"
    }
}

# 2) 重建「微信数据分析工具」快捷方式（目标指向本机项目根）
$lnk = Join-Path $desktop '微信数据分析工具.lnk'
$sc = $ws.CreateShortcut($lnk)
$startCmd = Join-Path $root 'start.cmd'
if (Test-Path $startCmd) {
    $sc.TargetPath = $startCmd
    $sc.WorkingDirectory = $root
} else {
    $sc.TargetPath = Join-Path $root 'desktop\node_modules\electron\dist\electron.exe'
    $sc.Arguments = '.'
    $sc.WorkingDirectory = Join-Path $root 'desktop'
}
$sc.Description = '微信数据分析工具'
$sc.Save()
Write-Host "已重建: $lnk -> $($sc.TargetPath)"

# 3) 重建「微信编辑器(网页版)」快捷方式（wxedit 打包在 handoff\wxedit）
$wxe = Join-Path $PSScriptRoot 'wxedit\server.py'
if (Test-Path $wxe) {
    $py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
    if (-not $py) {
        $cand = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'
        if (Test-Path $cand) { $py = $cand }
    }
    if ($py) {
        $lnk2 = Join-Path $desktop '微信编辑器(网页版).lnk'
        $sc2 = $ws.CreateShortcut($lnk2)
        $sc2.TargetPath = $py
        $sc2.Arguments = "`"$wxe`""
        $sc2.WorkingDirectory = (Split-Path -Parent $wxe)
        $sc2.Description = '微信编辑器（网页版，端口 8777）'
        $sc2.Save()
        Write-Host "已重建: $lnk2 -> $py $wxe"
    } else {
        Write-Host "未找到 pythonw.exe，请手动创建「微信编辑器(网页版)」快捷方式"
    }
}
