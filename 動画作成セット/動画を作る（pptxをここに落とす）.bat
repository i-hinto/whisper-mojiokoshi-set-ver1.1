@echo off
rem このセットはMITライセンスで提供しています。
rem Copyright (c) 2026 i-hinto(くわしくはLICENSE)
if "%~1"=="" (
  echo 音声を付けたいpptxを、このファイルのアイコンの上にドラッグして離してください。
  pause
  exit /b
)
set "HERE=%~dp0"
set "PY="
where py >nul 2>nul && (py --version >nul 2>nul && set "PY=py")
if not defined PY (python --version >nul 2>nul && set "PY=python")
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
if not defined PY for %%R in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3") do if not defined PY if exist "%%~R\python.exe" (call "%%~R\Scripts\activate.bat" "%%~R" >nul 2>nul & set "PY=%%~R\python.exe")
if not defined PY (
  echo Pythonが見つかりません。
  echo 次の場所を探しました: py / python / Python公式版 / Anaconda / Miniconda
  echo このメッセージを作成者に伝えてください。
  pause
  exit /b
)
echo 使うPython:
"%PY%" --version
"%PY%" -c "import win32com, av, numpy" >nul 2>nul
if errorlevel 1 (
  echo 初回の準備をしています（数分）…
  "%PY%" -m pip install pywin32 av numpy
)
echo.
echo 音声付きの動画を作っています: %~nx1
echo （PowerPointが裏で動きます。終わるまで画面を閉じないでください）
"%PY%" "%HERE%make_narrated_video.py" "%~1"
if errorlevel 1 (
  echo.
  echo 途中で止まりました。上のメッセージを確かめてください。
  pause
  exit /b
)
echo.
echo 終わりました。pptxと同じフォルダに「～_音声付き.mp4」ができています。
pause
