@echo off
setlocal
title Whisper文字起こしVer1.1
rem ============================================================
rem  文字起こし画面を開く(必要なものが入っていなければ、先に自動で入れる)
rem   1. Python 3.13.17 がなければ、python.org から入れる(確認してから)
rem   2. faster-whisper 1.2.1 / av 18.1.1 がなければ、入れる
rem   3. 文字起こし画面を開く
rem
rem  このセットはMITライセンスで提供しています。
rem  Copyright (c) 2026 i-hinto(くわしくはLICENSE)
rem ============================================================
set "HERE=%~dp0"
set "PYURL=https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe"
set "PYSHA=5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190"
set "PYDIR=%LocalAppData%\Programs\Python\Python313"
set "PY="

rem --- 1. Python 3.13 を探す ---
if exist "%PYDIR%\python.exe" set "PY=%PYDIR%\python.exe"
if defined PY goto have_py
py -3.13 -c "import sys" >nul 2>nul && for /f "delims=" %%p in ('py -3.13 -c "import sys;print(sys.executable)"') do set "PY=%%p"
rem (Anaconda などほかの Python は使わない。python.org の 3.13 だけを使う)
if defined PY goto have_py

echo.
echo Python 3.13 がまだ入っていません。
echo 公式サイト python.org から Python 3.13.17 をダウンロードして、自動で入れます。
echo 約30MB、数分かかります。自分のユーザー用に入れるので、管理者の権限はいりません。
echo.
choice /C YN /M "入れてよいですか(Y=はい / N=やめる)"
if errorlevel 2 goto cancel

set "TMPEXE=%TEMP%\python-3.13.17-amd64.exe"
echo.
echo ダウンロードしています…
curl.exe -L --fail -o "%TMPEXE%" "%PYURL%"
if errorlevel 1 goto dl_fail

echo ダウンロードしたファイルが本物か、公式の値と照らし合わせています…
certutil -hashfile "%TMPEXE%" SHA256 | findstr /i "%PYSHA%" >nul
if errorlevel 1 goto hash_fail
echo 照らし合わせました(公式の値と一致)。

echo インストールしています…(進み具合の小さな窓が出ます。そのまま待ってください)
start "" /wait "%TMPEXE%" /passive InstallAllUsers=0 InstallLauncherAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
del "%TMPEXE%" >nul 2>nul
if not exist "%PYDIR%\python.exe" goto inst_fail
set "PY=%PYDIR%\python.exe"
echo Python 3.13.17 を入れました。

:have_py
rem --- 2. faster-whisper を確かめる(版が違えば入れ直す) ---
"%PY%" -c "import sys, av, importlib.metadata as m; sys.exit(0 if m.version('faster-whisper')=='1.2.1' and av.__version__=='18.1.1' else 1)" >nul 2>nul
if not errorlevel 1 goto launch
echo.
echo 文字起こしのソフト faster-whisper を入れています(初回だけ。数分かかります)…
"%PY%" -m pip install --disable-pip-version-check "faster-whisper==1.2.1" "av==18.1.1"
if errorlevel 1 goto pip_fail
"%PY%" -c "import faster_whisper" >nul 2>nul
if errorlevel 1 goto pip_fail
echo faster-whisper を入れました。

:launch
rem --- 3. 文字起こし画面を開く(アイコンに落とした録音があれば、それも渡す) ---
set "PYW=%PY:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PY%"
start "" "%PYW%" "%HERE%whisper_gui.pyw" %*
exit /b

:cancel
echo やめました。Python を入れるときは、もう一度この「Whisper文字起こしVer1.1」を開いてください。
pause
exit /b
:dl_fail
echo.
echo ダウンロードできませんでした。インターネットにつながっているか確かめてください。
echo 職場のネットワークで止められている場合は、情報システム担当に相談してください。
pause
exit /b
:hash_fail
del "%TMPEXE%" >nul 2>nul
echo.
echo ダウンロードしたファイルが公式の値と一致しませんでした。安全のため、入れずに消しました。
echo この画面をスマートフォン等で撮影して、職場の情報システム担当に相談してください。
pause
exit /b
:inst_fail
echo.
echo Python をうまく入れられませんでした。
echo この画面をスマートフォン等で撮影して、職場の情報システム担当に相談してください。
pause
exit /b
:pip_fail
echo.
echo faster-whisper をうまく入れられませんでした。
echo この画面をスマートフォン等で撮影して、職場の情報システム担当に相談してください。
pause
exit /b
