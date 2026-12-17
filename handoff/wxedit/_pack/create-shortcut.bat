@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object -ComObject WScript.Shell; $p=Join-Path ([Environment]::GetFolderPath('Desktop')) 'WeChatDBEditor.lnk'; $s=$w.CreateShortcut($p); $s.TargetPath=Join-Path (Get-Location) 'start.bat'; $s.WorkingDirectory=(Get-Location).Path; $ico=Join-Path (Get-Location) 'icon.ico'; if(Test-Path $ico){$s.IconLocation=$ico+',0'}; $s.Description='WeChat DB Editor'; $s.Save(); Write-Host ('Shortcut created: '+$p)"
echo.
pause