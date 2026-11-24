@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0packaging\windows\copy_portable_instance.ps1" -SourceRoot "%~dp0."
if errorlevel 1 pause
