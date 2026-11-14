@echo off
rem qBittorrenti "Run external program on torrent finished" jaoks:
rem   "C:\Claude-projects\Video Estonian subtitles\estsub_auto.cmd" "%F"
rem Ei oota klahvivajutust; väljund läheb logs\estsub_auto.log faili.
rem Lukk hoiab tõlked järjekorras, kui mitu torrentit lõpeb korraga.
chcp 65001 >nul
setlocal
set "LOGDIR=%~dp0logs"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"
set "LOG=%LOGDIR%\estsub_auto.log"
set "LOCK=%LOGDIR%\estsub_auto.lock"

:lock
2>nul (
  9>"%LOCK%" (
    call :run "%~1"
    (call )
  )
) || (timeout /t 30 /nobreak >nul & goto lock)
exit /b 0

:run
>>"%LOG%" echo.
>>"%LOG%" echo ===== %date% %time%  %~1
python -u "%~dp0estsub.py" "%~1" >>"%LOG%" 2>&1
>>"%LOG%" echo ----- exit %errorlevel%
exit /b 0
