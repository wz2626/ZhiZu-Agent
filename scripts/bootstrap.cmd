@echo off
setlocal DisableDelayedExpansion
set "ERRORLEVEL="
chcp 65001 >nul
pushd "%~dp0.." || (
    echo 无法进入程序目录，请检查路径和访问权限。
    exit /b 1
)
if exist "python\python.exe" goto portable
set "launch_result=1"
if exist "python" goto damaged
if exist "build-manifest.json" goto damaged
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -I -c "import sys;sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize.bit_length() != 63)" >nul 2>&1
    if errorlevel 0 if not errorlevel 1 (
        ".venv\Scripts\python.exe" -X utf8 scripts\launcher.py %1
        goto finished
    )
    echo 项目虚拟环境需要 64 位 Python 3.12。请先将 .venv 改名备份，再重新双击。
    goto failed
)
py -3.12 -I -c "import sys;sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize.bit_length() != 63)" >nul 2>&1
if errorlevel 0 if not errorlevel 1 (
    py -3.12 -X utf8 scripts\launcher.py %1
    goto finished
)
for /f "delims=" %%P in ('where python.exe 2^>nul ^| findstr /i /v "\\WindowsApps\\"') do (
    "%%P" -I -c "import sys;sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize.bit_length() != 63)" >nul 2>&1
    if errorlevel 0 if not errorlevel 1 (
        "%%P" -X utf8 scripts\launcher.py %1
        goto finished
    )
)
echo 请先安装 Windows 64 位 Python 3.12（含 py 启动器），再双击本文件。
echo https://www.python.org/downloads/windows/
goto failed

:portable
set "PYTHONHOME="
set "PYTHONPATH="
set "VIRTUAL_ENV="
set "PATH=%CD%\python;%CD%\python\DLLs;%SystemRoot%\System32;%SystemRoot%"
"%CD%\python\python.exe" -I -B -X utf8 -c "import sys, encodings" >nul 2>&1
set "launch_result=%errorlevel%"
if not "%launch_result%"=="0" goto damaged
"%CD%\python\python.exe" -I -B -X utf8 scripts\launcher.py %1
goto finished

:damaged
echo 内置 Python 缺失或无法启动，请完整复制绿色包，并检查微软 Visual C++ x64 运行库。
echo https://aka.ms/vc14/vc_redist.x64.exe
:failed
goto return_code
:finished
set "launch_result=%errorlevel%"
:return_code
popd
exit /b %launch_result%
