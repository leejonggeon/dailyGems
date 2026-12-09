@echo off
chcp 65001 >nul
rem 알짜정보 데일리 - 수집 1회 실행 (작업 스케줄러에서 매일 호출)
cd /d "%~dp0"
if not exist logs mkdir logs
python -X utf8 collector\collect.py >> logs\collect.log 2>&1
echo [%date% %time%] exit=%errorlevel% >> logs\collect.log
