@echo off
setlocal

for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
set "TARGET_BASE=%USERPROFILE%\Documents\Ableton\User Library\Remote Scripts"
set "TARGET_DIR=%TARGET_BASE%\AbletonWebRemote"
set "SOURCE_DIR=%ROOT_DIR%\remote_script\AbletonWebRemote"

echo ============================================================
echo   Ableton Web Remote - Installer for Ableton Live 12 (Windows)
echo ============================================================
echo.

if not exist "%SOURCE_DIR%" (
  echo ERROR: Could not find "%SOURCE_DIR%"
  pause
  exit /b 1
)

if not exist "%TARGET_BASE%" mkdir "%TARGET_BASE%"
if exist "%TARGET_DIR%" rmdir /s /q "%TARGET_DIR%"
xcopy /E /I /Q /Y "%SOURCE_DIR%" "%TARGET_DIR%" >nul
if exist "%TARGET_DIR%\__pycache__" rmdir /s /q "%TARGET_DIR%\__pycache__"

echo Installed AbletonWebRemote to:
echo   %TARGET_DIR%
echo.
echo Next steps in Ableton Live 12:
echo   1. Restart Ableton Live 12 (if it is already open).
echo   2. Open Settings (Ctrl + ,) -^> Link, Tempo ^& MIDI.
echo   3. Under 'Control Surface', select: AbletonWebRemote
echo      (Leave Input and Output set to 'None'.)
echo   4. If Windows Defender Firewall asks, click 'Allow' for Private networks.
echo.
echo That's it! When Ableton Live 12 starts, a browser tab with the
echo scannable QR code will open automatically (you can toggle that
echo on/off inside the QR popup, or double-click 'windows\Show-QR-Code.url').
echo.
pause
