@echo off
cd /d "%~dp0"
docker compose up -d
timeout /t 5 /nobreak >nul
cd backend
pip install -e ".[dev]" 2>nul || pip install -e .
cd ..\frontend
call npm install
echo.
echo ProcureSwarm ready. Run:
echo   Backend:  cd backend ^&^& uvicorn procureswarm.main:app --reload --app-dir src --port 8000
echo   Frontend: cd frontend ^&^& npm run dev
