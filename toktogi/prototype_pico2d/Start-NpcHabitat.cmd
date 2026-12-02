@echo off
call "%~dp0Start-Toktogi.cmd" --profile habitat %*
exit /b %errorlevel%
