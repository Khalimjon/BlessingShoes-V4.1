@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto nopy
if not exist ".venv\Scripts\python.exe" (
 py -3 -m venv .venv
 if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -c "import pypdf,pdfplumber,openpyxl,xlrd" >nul 2>nul
if errorlevel 1 (
 .venv\Scripts\python.exe -m pip install -r requirements.txt
 if errorlevel 1 goto fail
)
.venv\Scripts\python.exe app.py
if errorlevel 1 goto fail
exit /b 0
:nopy
echo Install Python 3 from https://www.python.org/downloads/windows/ with Python launcher enabled.
pause
exit /b 1
:fail
echo Startup failed. See error above.
pause
exit /b 1
