@echo off
rem Inicia sesion en Compras MX a mano y, al terminar, lanza el autopiloto.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" iniciar-sesion --portal comprasmx
if errorlevel 1 (pause & exit /b 1)
schtasks /run /tn "CMRG Bases Autopiloto"
timeout /t 8
