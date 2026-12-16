@echo off
chcp 65001 >nul
rem Wait until Google Drive (G:) is ready, then run logger.py.
rem If logger stops, start it again after 30 s. Close this window to quit.
set "PCDIR=G:\내 드라이브\26-2\04_실감피지컬컴퓨팅\06_실습\pc"
:wait
if not exist "%PCDIR%\logger.py" (
  echo Waiting for Google Drive...
  timeout /t 30 >nul
  goto wait
)
cd /d "%PCDIR%"
:run
python logger.py
echo logger stopped - restart in 30 s (close this window to quit)
timeout /t 30 >nul
goto run
