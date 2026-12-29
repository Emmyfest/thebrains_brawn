@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv || goto :fail
.venv\Scripts\python -m pip install -r requirements.txt || goto :fail
.venv\Scripts\python -m flask --app app db upgrade || goto :fail
.venv\Scripts\python -m flask --app app init-data || goto :fail
echo.
echo Setup finished.
echo   Your own admin account:  .venv\Scripts\python -m flask --app app create-founder
echo   Demo records to explore: .venv\Scripts\python -m flask --app app demo-data
echo   Start the website:       run.bat
goto :eof
:fail
echo Setup stopped because of the error above.
exit /b 1
