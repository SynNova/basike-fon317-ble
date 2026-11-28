@echo off
rem Substituto do mkdir_win -p do SDK Jieli (que depende de libintl3.dll ausente no clone do GitHub).
if "%~1"=="-p" shift
:loop
if "%~1"=="" exit /b 0
set "D=%~1"
set "D=%D:/=\%"
if not exist "%D%\" mkdir "%D%" 2>nul
shift
goto loop
