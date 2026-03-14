@echo off
chcp 65001 >nul 2>&1
setlocal
cd /d "%~dp0"
title YT TikTok Bot - Launcher
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo  ___  ___  ________  ________  ___       ________  ___  ___  ________  ________
echo ^|\\  \\^|\\  \\^|\\   __  \\^|\\   __  \\^|\\  \\     ^|\\   __  \\^|\\  \\^|\\  \\^|\\   ____\\^|\\   __  \\
echo ^|\\ \\  \\\\  \\ \\  \\^|\\  \\ \\  \\^|\\  \\ \\  \\    ^| \\  \\^|\\  \\ \\  \\\\  \\ \\  \\^|___^|\\ \\  \\^|\\  \\
echo  \\ \\  \\\\  \\ \\  \\\\\\  \\ \\  \\\\^|  \\ \\  \\    ^| \\  \\\\\\  \\ \\  \\\\  \\ \\  \\    \\ \\   __  \\
echo   \\ \\  \\\\  \\ \\  \\\\\\  \\ \\  \\^| ^|  \\ \\  \\____^| \\ \\\\  \\ \\  \\\\  \\ \\  \\____\\ \\  \\^|\\  \\
echo    \\ \\_______\\ \\_______\\ \\__\\ \\__\\ \\_______\\ \\ \\_______\\ \\_______\\ \\_______\\ \\_______\\
echo     \\^|_______^|\\^|_______^|\\^|__^|\\^|__^|\\^|_______^|  \\^|_______^|\\^|_______^|\\^|_______^|\\^|_______^|
echo.
echo  +-----------------------------------------------------------------+
echo  ^|         TikTok Bot  x  YouTube Downloader  -  Launcher         ^|
echo  +-----------------------------------------------------------------+
echo.

where python >nul 2>&1
if %errorlevel%==0 (
    python launcher.py
    goto :done
)

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 launcher.py
    goto :done
)

echo  [ERROR] Python not found in PATH.
echo  Install Python 3.11+ from https://python.org
echo  Make sure to check "Add Python to PATH" during install.
echo.
pause
exit /b 1

:done
if %errorlevel% neq 0 (
    echo.
    echo  [ERROR] Launcher exited with an error. Check output above.
)
echo.
pause
endlocal
