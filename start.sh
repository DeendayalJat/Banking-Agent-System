#!/usr/bin/env bash
# One-command start for Mac/Linux:  ./start.sh
set -e
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Python 3.10+ is required"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo ">> Created .env from .env.example. Edit MYSQL_USER / MYSQL_PASSWORD / JWT_SECRET / WEBHOOK_SECRET, then run ./start.sh again."
  exit 0
fi
echo ">> Open http://localhost:8000/  (API docs: http://localhost:8000/docs)"
uvicorn app.main:app --host 0.0.0.0 --port 8000
