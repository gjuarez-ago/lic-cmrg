@echo off
rem Entra a Compras MX a mano y, al terminar, lanza el autopiloto. Igual que Perfil ^> Conectar en el visor.
"C:\CMRG\venv-bases\Scripts\cmrg-bases.exe" iniciar-sesion --portal comprasmx --continuar
if errorlevel 1 (pause & exit /b 1)
timeout /t 8
