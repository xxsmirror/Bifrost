@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

rem Bifrost 静默后台启动：pythonw.exe 无黑框常驻，防重复启动，日志落盘可查
set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
cd /d "%ROOT%"

set "DATA_DIR=%ROOT%\data"
set "LOG_DIR=%DATA_DIR%\logs"
set "PID_FILE=%DATA_DIR%\bifrost.pid"
set "UVICORN_LOG=%LOG_DIR%\uvicorn.log"
set "UVICORN_ERR_LOG=%LOG_DIR%\uvicorn.err.log"
set "HEALTH_URL=http://127.0.0.1:18420/api/health"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1

rem ---- 防重复启动 1：PID 文件指向的进程仍在运行 ----
if exist "%PID_FILE%" (
  set "OLD_PID="
  for /f "usebackq tokens=1" %%p in ("%PID_FILE%") do if not defined OLD_PID set "OLD_PID=%%p"
  if defined OLD_PID (
    tasklist /FI "PID eq !OLD_PID!" /NH 2>nul | findstr /I "python" >nul
    if not errorlevel 1 (
      echo [Bifrost] 已在运行（PID !OLD_PID!），无需重复启动。
      exit /b 0
    )
  )
)

rem ---- 防重复启动 2：健康检查端口已响应 ----
curl.exe --noproxy "*" -s -m 2 -f "%HEALTH_URL%" >nul 2>&1
if not errorlevel 1 (
  echo [Bifrost] 127.0.0.1:18420 已在监听，无需重复启动。
  exit /b 0
)

rem ---- 定位 Bifrost Conda 环境的 pythonw.exe（可用 BIFROST_PYTHONW 覆盖）----
set "PYTHONW="
if defined BIFROST_PYTHONW call :try_pythonw "%BIFROST_PYTHONW%"
if not defined PYTHONW if defined CONDA_EXE (
  for %%I in ("%CONDA_EXE%\..\..") do call :try_pythonw "%%~fI\envs\bifrost\pythonw.exe"
)
if not defined PYTHONW if defined CONDA_PREFIX (
  for %%I in ("%CONDA_PREFIX%\..") do call :try_pythonw "%%~fI\envs\bifrost\pythonw.exe"
)
if not defined PYTHONW call :try_pythonw "%USERPROFILE%\miniconda3\envs\bifrost\pythonw.exe"
if not defined PYTHONW call :try_pythonw "%USERPROFILE%\miniforge3\envs\bifrost\pythonw.exe"
if not defined PYTHONW call :try_pythonw "%USERPROFILE%\anaconda3\envs\bifrost\pythonw.exe"
if not defined PYTHONW call :try_pythonw "%ProgramData%\miniconda3\envs\bifrost\pythonw.exe"
if not defined PYTHONW call :try_pythonw "%ProgramData%\anaconda3\envs\bifrost\pythonw.exe"
for %%R in (C D E F) do if not defined PYTHONW call :try_pythonw "%%R:\PythonEnvironment\conda\envs\bifrost\pythonw.exe"

if not defined PYTHONW (
  echo [Bifrost] 未找到 Bifrost 环境的 pythonw.exe，请设置环境变量 BIFROST_PYTHONW 指向它。
  exit /b 1
)

rem ---- uvicorn 控制台日志单文件上限 5MB，超限滚动为 .old ----
if exist "%UVICORN_LOG%" (
  set "LOG_SIZE=0"
  for %%A in ("%UVICORN_LOG%") do set "LOG_SIZE=%%~zA"
  if !LOG_SIZE! GTR 5242880 move /y "%UVICORN_LOG%" "%LOG_DIR%\uvicorn.old.log" >nul 2>&1
)
if exist "%UVICORN_ERR_LOG%" (
  set "LOG_SIZE=0"
  for %%A in ("%UVICORN_ERR_LOG%") do set "LOG_SIZE=%%~zA"
  if !LOG_SIZE! GTR 5242880 move /y "%UVICORN_ERR_LOG%" "%LOG_DIR%\uvicorn.err.old.log" >nul 2>&1
)

rem ---- 无黑框后台启动（应用日志由 main.py 轮转写入 data\logs\bifrost.log）----
rem 注意：pythonw.exe 必须带有效的 stdout/stderr 句柄，否则 uvicorn 会立即退出
set "BIFROST_ROOT=%ROOT%"
set "BIFROST_UVICORN_OUT=%UVICORN_LOG%"
set "BIFROST_UVICORN_ERR=%UVICORN_ERR_LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath $env:PYTHONW -ArgumentList '-m','uvicorn','bifrost.main:app','--host','127.0.0.1','--port','18420' -WorkingDirectory $env:BIFROST_ROOT -WindowStyle Hidden -RedirectStandardOutput $env:BIFROST_UVICORN_OUT -RedirectStandardError $env:BIFROST_UVICORN_ERR"
if errorlevel 1 (
  echo [Bifrost] 启动失败：无法通过 PowerShell 拉起后台进程。
  exit /b 1
)

rem ---- 等待健康检查就绪（最多约 20 秒）----
set /a TRIES=0
:wait_health
curl.exe --noproxy "*" -s -m 2 -f "%HEALTH_URL%" >nul 2>&1
if not errorlevel 1 (
  echo [Bifrost] 启动成功：%HEALTH_URL% （PID 见 %PID_FILE%）
  exit /b 0
)
set /a TRIES+=1
if !TRIES! GEQ 20 (
  echo [Bifrost] 启动超时，请查看日志：%LOG_DIR%\bifrost.log 与 %UVICORN_ERR_LOG%
  exit /b 1
)
ping -n 2 127.0.0.1 >nul
goto wait_health

:try_pythonw
if not defined PYTHONW if exist "%~1" set "PYTHONW=%~1"
exit /b 0
