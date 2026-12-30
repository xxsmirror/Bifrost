@echo off
setlocal
chcp 65001 >nul

rem 一键开关 Windows 开机自启：在 Startup 目录创建/移除指向 start_bifrost.vbs 的快捷方式
set "BIFROST_SCRIPTS_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { $startup=[Environment]::GetFolderPath('Startup'); $lnk=Join-Path $startup 'Bifrost.lnk'; if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force; Write-Host '[Bifrost] 已移除开机自启。' } else { $vbs=Join-Path $env:BIFROST_SCRIPTS_DIR 'start_bifrost.vbs'; $q=[char]34; $ws=New-Object -ComObject WScript.Shell; $sc=$ws.CreateShortcut($lnk); $sc.TargetPath='wscript.exe'; $sc.Arguments=$q + $vbs + $q; $sc.WorkingDirectory=(Split-Path -Parent $env:BIFROST_SCRIPTS_DIR); $sc.WindowStyle=7; $sc.Description='Bifrost silent autostart'; $sc.Save(); Write-Host '[Bifrost] 已开启开机自启。' } } catch { Write-Host ('[Bifrost] 操作失败：' + $_.Exception.Message); exit 1 }"
if errorlevel 1 exit /b 1
exit /b 0
