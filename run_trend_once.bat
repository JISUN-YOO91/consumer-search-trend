@echo off
chcp 65001 > nul
setlocal
cd /d "%~dp0"

echo ========================================================
echo  소비자 검색 Trend 즉시 수집 + 내 카카오톡 전송
echo ========================================================
".\.venv\Scripts\python.exe" trend_collector.py --once
pause
