@echo off
chcp 65001 >nul 2>&1
setlocal EnableDelayedExpansion
title Autonomous eBay Shopping Assistant - Server

cd /d "%~dp0"
call start_automobius.bat
