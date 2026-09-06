@echo off
rem Nightly entry point (what Task Scheduler runs). Usage: run.bat [extra jobradar args]
cd /d "%~dp0"
python -m jobradar run %*
