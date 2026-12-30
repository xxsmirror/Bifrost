@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

rem Bifrost 静默停止：优先按 data\bifrost.pid 精准结束，兜底清理 18420 端口监听进程
set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PID_FILE=%ROOT%\data\bifrost.pid"
set "STOPPED=0"

if exist "%PID_FILE%" (
  set "PID="
  for /f "usebackq tokens=1" %%p in ("%PID_FILE%") do if not defined PID set "PID=%%p"
  if defined PID (
    tasklist /FI "PID eq !PID!" /NH 2>nul | findstr /I "python" >nul
    if not errorlevel 1 (
      taskkill /PID !PID! /T /F >nul 2>&1
      if not errorlevel 1 (
        echo [Bifrost] 已停止后台进程（PID !PID!）。
        set "STOPPED=1"
      )
    )
  )
  del /f /q "%PID_FILE%" >nul 2>&1
)

if "!STOPPED!"=="0" (
  for /f "tokens=5" %%p in ('netstat -ano ^| findstr /C:":18420" ^| findstr /C:"LISTENING"') do (
    taskkill /PID %%p /T /F >nul 2>&1
    if not errorlevel 1 (
      echo [Bifrost] 已停止监听 18420 的进程（PID %%p）。
      set "STOPPED=1"
    )
  )
  if exist "%PID_FILE%" del /f /q "%PID_FILE%" >nul 2>&1
)

if "!STOPPED!"=="0" echo [Bifrost] 未发现正在运行的 Bifrost 后台进程。
exit /b 0
