@echo off
echo Opening Train IVR Frontend...
echo.
cd /d "%~dp0..\frontend"
start index.html
echo.
echo Frontend should open in your default browser.
echo Make sure the backend server is running on http://localhost:8000
echo.
pause

