@echo off
chcp 65001 >nul
rem 로컬 웹서버로 사이트 열기 (index.html 을 그냥 더블클릭해도 됩니다)
cd /d "%~dp0"
start "" http://localhost:8000
python serve.py
