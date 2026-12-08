@echo off
echo Starting Train IVR Backend Server...
echo.
cd /d "%~dp0..\backend"
python -m uvicorn main:app --reload
pause

