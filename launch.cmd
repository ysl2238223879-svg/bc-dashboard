@echo off
setlocal
cd /d "%~dp0"
title BC Dashboard V2 - local paper trading
where node.exe >nul 2>&1 || (echo Node.js 22.20 or later is required. & pause & exit /b 1)
node -e "fetch('http://127.0.0.1:18765/api/state',{signal:AbortSignal.timeout(2000)}).then(r=>r.json()).then(s=>process.exit(s.accounts?0:1)).catch(()=>process.exit(1))"
if not errorlevel 1 (
  start "" http://127.0.0.1:18765/
  exit /b 0
)
if not exist "node_modules\undici" (
  call npm.cmd ci --ignore-scripts --no-audit --no-fund
  if errorlevel 1 (pause & exit /b 1)
)
echo Keep this window open for simulation. Press Ctrl+C to stop.
start "" http://127.0.0.1:18765/
node server/main.js
if errorlevel 1 pause
