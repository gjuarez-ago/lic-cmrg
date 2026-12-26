@echo off
rem Pide las llaves de Cloudflare R2, las guarda cifradas y hace la primera subida.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" r2-configurar
if errorlevel 1 (pause & exit /b 1)
echo.
echo Subiendo. No cierres esta ventana; si se corta, se puede reanudar.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" r2-subir
pause
