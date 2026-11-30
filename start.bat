@echo off
REM One-command start for Windows: double-click start.bat
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv || ( echo Python 3.10+ is required & pause & exit /b 1 ) )
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
if not exist .env (
  copy .env.example .env >nul
  echo Created .env from .env.example. Edit MYSQL_USER / MYSQL_PASSWORD / JWT_SECRET / WEBHOOK_SECRET, then run start.bat again.
  pause & exit /b 0
)
echo Open http://localhost:8000/  (API docs: http://localhost:8000/docs)
uvicorn app.main:app --host 0.0.0.0 --port 8000
