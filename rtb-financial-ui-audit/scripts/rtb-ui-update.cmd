@echo off
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo Python 3 is required 1>&2
exit /b 1
:use_py
py -3 "%~dp0rtb_ui_update.py" %*
exit /b %errorlevel%
:use_python
python "%~dp0rtb_ui_update.py" %*
exit /b %errorlevel%
