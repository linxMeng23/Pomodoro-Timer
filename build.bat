@echo off
chcp 65001 >nul
echo ============================================
echo     番茄钟应用 - 打包脚本
echo ============================================
echo.

REM 检查 Python 是否安装
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.10+
    pause
    exit /b 1
)

REM 检查 PyInstaller 是否安装
pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo [信息] 正在安装 PyInstaller...
    pip install pyinstaller
    if errorlevel 1 (
        echo [错误] PyInstaller 安装失败
        pause
        exit /b 1
    )
)

REM 检查 pygame 是否安装（pygame-ce 提供相同的 pygame 包名，且支持新版 Python）
python -c "import pygame" >nul 2>&1
if errorlevel 1 (
    echo [信息] 正在安装 pygame-ce...
    pip install pygame-ce
    if errorlevel 1 (
        echo [错误] pygame 安装失败，打包出的程序将没有声音。
        echo        原版 pygame 可能没有当前 Python 版本的 wheel，请改用 pygame-ce。
        pause
        exit /b 1
    )
)

echo.
echo [信息] 开始打包...
echo.

REM 使用 spec 文件打包
pyinstaller PomodoroTimer.spec --clean

if errorlevel 1 (
    echo.
    echo [错误] 打包失败！
    pause
    exit /b 1
)

echo.
echo ============================================
echo     打包完成！
echo ============================================
echo.
echo 可执行文件位置：dist\PomodoroTimer.exe
echo.
echo 首次运行时，程序默认在 %%LOCALAPPDATA%%\PomodoroTimer\ 下生成：
echo   - sounds\ 文件夹（内置铃声缓存）
echo   - settings.v2.json（配置文件）
echo 便携模式（同目录有 pomodoro_portable.flag 或旧 pomodoro_config.json）则生成在 exe 同目录下。
echo.

REM 打开输出目录
explorer dist

pause
