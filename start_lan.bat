@echo off
REM Opens the page to every device in the local network. There is no password.
call "%~dp0start.bat" --bind 0.0.0.0 %*
exit /b %ERRORLEVEL%
