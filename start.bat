@echo off
REM Only ASCII above the last line: cmd misreads UTF-8 text in commands. The messages at the end are data.
setlocal
title H3 Storyboard Tela
cd /d "%~dp0"
for /f "tokens=2 delims=:" %%a in ('chcp') do set "OLDCP=%%a"
chcp 65001 >nul

REM Own environment in .\venv: nothing from other Python programs on this PC is used, and nothing is installed there.
set "PYTHONPATH="
set "PYTHONHOME="
set "VPY=venv\Scripts\python.exe"

REM A venv copied from another PC, or whose Python was removed, exists but does not run: try it, do not only look for it.
if exist "%VPY%" "%VPY%" -c "import sys; sys.exit(sys.version_info < (3, 11) or sys.prefix == sys.base_prefix)" >nul 2>&1 && goto run

set "PY="
py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python"
if not defined PY goto nopython
call :say 3
%PY% -m venv --clear venv
if errorlevel 1 goto novenv

:run
"%VPY%" server.py --open %*
set "CODE=%ERRORLEVEL%"
if "%CODE%"=="0" goto end
call :say 2
pause
goto end

:nopython
set "CODE=1"
call :say 1
pause
goto end

:novenv
set "CODE=1"
call :say 4
pause

:end
chcp %OLDCP% >nul
exit /b %CODE%

:say
echo.
for /f "tokens=1* delims=#" %%a in ('findstr /b /c:"::%1#" "%~f0"') do echo %%b
echo.
exit /b 0

::1#找不到 Python 3.11 或更新的版本。
::1#請到 https://www.python.org/downloads/ 下載安裝，安裝時勾選 Add python.exe to PATH，再重新執行。
::2#伺服器沒有正常執行，原因寫在上面。
::3#第一次啟動，正在建立這個網站專用的 Python 環境（venv 資料夾），請稍候。
::4#建立 venv 資料夾失敗，原因寫在上面。請確認磁碟空間和資料夾的寫入權限，再重新執行。
