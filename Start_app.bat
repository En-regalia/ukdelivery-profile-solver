@echo off
rem Double-click to start the planning app. It opens in your browser; close this window to stop it.
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
python -m streamlit run app.py
pause
