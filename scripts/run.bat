@echo off
cd /d "%~dp0..\backend"
set PYTHONPATH=src
start "ProcureSwarm API" cmd /k uvicorn procureswarm.main:app --reload --host 0.0.0.0 --port 8000
cd /d "%~dp0..\frontend"
start "ProcureSwarm UI" cmd /k npm run dev
echo ProcureSwarm starting: http://localhost:5173
