@echo off
rem Runs the adria CLI.
python "%~dp0..\cli\adria.py" %*
exit /b %errorlevel%
