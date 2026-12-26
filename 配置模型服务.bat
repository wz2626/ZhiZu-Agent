@echo off
setlocal DisableDelayedExpansion
set "ERRORLEVEL="
chcp 65001 >nul
pushd "%~dp0" || (
    echo 无法进入程序目录，请检查路径和访问权限。
    pause
    exit /b 1
)
call "scripts\bootstrap.cmd" configure
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
