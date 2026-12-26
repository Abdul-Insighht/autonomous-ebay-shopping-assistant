@echo off
chcp 65001 >nul 2>&1
setlocal EnableDelayedExpansion
title Autonomous eBay Shopping Assistant - Gateway Server

cd /d "%~dp0"

echo ======================================================
echo    Autonomous eBay Shopping Assistant - Gateway
echo ======================================================
echo.
echo [1/2] Checking port 8000...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :8000 ^| findstr LISTENING 2^>nul') do (
    echo Port 8000 is in use by PID %%a. Stopping old process...
    taskkill /PID %%a /F >nul 2>&1
)

echo [2/2] Starting eBay Shopping Assistant on port 8000...
echo Dashboard URL: http://localhost:8000/dashboard
echo WebSocket URL: ws://localhost:8000/ws
echo.
python scripts\run_gateway.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Server stopped with exit code %ERRORLEVEL%.
    pause
)
