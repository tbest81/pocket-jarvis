@echo off
rem Renew the Gmail permission: sign in in the browser, then copy the new token to the server and restart Jarvis.
rem The server address is JARVIS_SERVER in %USERPROFILE%\jarvis-data\laptop.env
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "SERVER="
for /f "usebackq tokens=1,* delims==" %%a in ("%USERPROFILE%\jarvis-data\laptop.env") do if "%%a"=="JARVIS_SERVER" set "SERVER=%%b"
if "%SERVER%"=="" (echo JARVIS_SERVER is missing in jarvis-data\laptop.env & goto end)
"%PY%" "%~dp0google_auth.py"
if errorlevel 1 goto end
scp "%USERPROFILE%\jarvis-data\google_token.json" %SERVER%:/home/jarvis/jarvis-data/google_token.json
ssh %SERVER% "chown jarvis:jarvis /home/jarvis/jarvis-data/google_token.json; chmod 600 /home/jarvis/jarvis-data/google_token.json; systemctl restart jarvis; echo Jarvis restarted with the new Gmail permission"
:end
pause
