@echo off
title CampusMate
cd /d "D:\My Project\CampusMate"
".venv\Scripts\python.exe" -m streamlit run streamlit_app.py --server.port 8501
pause
