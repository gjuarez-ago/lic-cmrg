@echo off
rem Visor de expedientes CMRG: abre http://127.0.0.1:8086 (solo en esta PC).
cd /d "%~dp0backend"
start "" http://127.0.0.1:8086
"C:\Program Files\Java\jdk-17\bin\java.exe" -jar target\cmrg-visor-0.1.0.jar
