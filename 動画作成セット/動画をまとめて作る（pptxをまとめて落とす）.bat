@echo off
rem このセットはMITライセンスで提供しています。
rem Copyright (c) 2026 i-hinto(くわしくはLICENSE)
if "%~1"=="" (
  echo 動画にしたいpptxを、まとめて選んで、このファイルのアイコンの上に落としてください。
  echo 番号は、ファイル名の先頭の番号(01_、02_など)をそのまま使います。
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
echo 音声付きの動画をまとめて作っています。
echo （PowerPointが裏で動きます。終わるまで画面を閉じないでください）
"%PY%" "%HERE%make_videos_all.py" %*
if errorlevel 1 (
  echo.
  echo 途中で止まりました。上のメッセージを確かめてください。
  pause
  exit /b
)
echo.
echo 終わりました。「音声付き動画」フォルダを確かめてください。
pause
