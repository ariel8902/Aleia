@echo off
cd /d "%~dp0"
title Aleia - Super IA Multi-Agente
echo Iniciando Aleia en http://localhost:8502 ...
streamlit run app.py --server.port 8502
pause