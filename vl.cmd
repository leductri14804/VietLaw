@echo off
rem VietLaw console. Type  vl --help  for the commands.
chcp 65001 >nul <nul
"%~dp0venv\Scripts\python.exe" "%~dp0app\cli.py" %*
