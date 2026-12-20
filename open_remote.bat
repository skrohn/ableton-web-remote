@echo off
setlocal

set "URL_FILE=%USERPROFILE%\Documents\Ableton\User Library\Remote Scripts\AbletonWebRemote\current_url.txt"
set "URL=http://localhost:8080"

if exist "%URL_FILE%" (
  set /p URL=<"%URL_FILE%"
)

echo Opening Ableton Web Remote QR Code at: %URL%/?qr=1
start "" "%URL%/?qr=1"
