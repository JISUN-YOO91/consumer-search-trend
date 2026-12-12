@echo off
chcp 65001 > nul
setlocal
cd /d "%~dp0"

echo ========================================================
echo  소비자 검색 Trend 매일 자동 실행 스케줄러
echo ========================================================
".\.venv\Scripts\python.exe" trend_collector.py
pause
