@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "URL=%~1"
if "%URL%"=="" set /p URL=请输入影视站网址（例：https://www.example.com）: 
if "%URL%"=="" (
  echo 没输入网址。
  pause
  exit /b 1
)

where python >nul 2>nul
if errorlevel 1 (
  echo 没检测到 python，先装 Python 3.8+ 并勾选 Add Python to PATH。
  pause
  exit /b 1
)

echo.
echo === 正在探测站点并生成视频源 ===
python "url2src.py" "%URL%" -o out --serve 8787
echo.
echo 生成的文件在 out 目录；上面打印的地址直接填进软件的视频源里。
pause