@echo off
setlocal DisableDelayedExpansion
set "ERRORLEVEL="
chcp 65001 >nul
pushd "%~dp0" || (
    echo 无法进入程序目录，请检查路径和访问权限。
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo 请先使用 启动智租博弈.bat 准备开发环境。
    popd
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -I -B -X utf8 scripts\build_windows_portable.py
set "result=%errorlevel%"
popd
pause
exit /b %result%
