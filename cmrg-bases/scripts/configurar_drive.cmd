@echo off
rem Autoriza la cuenta de Google Drive, guarda el permiso cifrado y hace la primera copia.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" drive-configurar
if errorlevel 1 (pause & exit /b 1)
echo.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" drive-subir
pause
