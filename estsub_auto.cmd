@echo off
rem qBittorrenti "Run external program on torrent finished" jaoks:
rem   "C:\Claude-projects\Video Estonian subtitles\estsub_auto.cmd" "%F" "%L"
rem Kategooria filter, jarjekord (lukk) ja logi on estsub_auto.py-s.
python -u "%~dp0estsub_auto.py" "%~1" "%~2"
