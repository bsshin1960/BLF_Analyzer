@echo off
chcp 65001 >nul
echo ============================================================
echo  BLF Analyzer (--onedir) Build Script
echo ============================================================
cd /d "%~dp0"

python -m PyInstaller --noconfirm --clean --windowed --onedir ^
  --name "BLF_Analyzer_onedir" ^
  --add-data "assets;assets" ^
  --hidden-import "can.io.blf" ^
  --hidden-import "pyqtgraph" ^
  --hidden-import "cantools" ^
  --hidden-import "openpyxl" ^
  --hidden-import "googleapiclient.discovery" ^
  --hidden-import "googleapiclient.http" ^
  --hidden-import "google.oauth2.service_account" ^
  --hidden-import "google.oauth2.credentials" ^
  --hidden-import "google_auth_oauthlib.flow" ^
  --exclude-module torch ^
  --exclude-module tensorflow ^
  --exclude-module onnxruntime ^
  --exclude-module scipy ^
  --exclude-module numba ^
  --exclude-module llvmlite ^
  --exclude-module sklearn ^
  --exclude-module cv2 ^
  --exclude-module IPython ^
  --exclude-module jupyter ^
  --exclude-module pytest ^
  --exclude-module PyQt6 ^
  --exclude-module PyQt5 ^
  --exclude-module tkinter ^
  --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.Qt3DCore ^
  --exclude-module PySide6.Qt3DRender ^
  --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.QtMultimedia ^
  --exclude-module PySide6.QtPdf ^
  --exclude-module PySide6.QtCharts ^
  --exclude-module PySide6.QtDataVisualization ^
  --exclude-module PySide6.QtBluetooth ^
  --exclude-module PySide6.QtNfc ^
  --exclude-module PySide6.QtPositioning ^
  --exclude-module PySide6.QtSensors ^
  --exclude-module PySide6.QtSerialPort ^
  --exclude-module PySide6.QtSql ^
  --exclude-module PySide6.QtWebSockets ^
  --exclude-module PySide6.QtDesigner ^
  --exclude-module PySide6.QtHelp ^
  app.py

if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Build failed!
    pause
    exit /b 1
)

if not exist "Create_onedir" mkdir "Create_onedir"
if exist "Create_onedir\_internal" rmdir /s /q "Create_onedir\_internal"
if exist "Create_onedir\BLF_Analyzer_onedir.exe" del /f /q "Create_onedir\BLF_Analyzer_onedir.exe"
move /y "dist\BLF_Analyzer_onedir\BLF_Analyzer_onedir.exe" "Create_onedir\BLF_Analyzer_onedir.exe" >nul
move /y "dist\BLF_Analyzer_onedir\_internal" "Create_onedir\_internal" >nul
if exist "gdrive_oauth.json" copy /y "gdrive_oauth.json" "Create_onedir\gdrive_oauth.json" >nul
if exist "gdrive_token.json" copy /y "gdrive_token.json" "Create_onedir\gdrive_token.json" >nul
if exist "dist\BLF_Analyzer_onedir" rmdir /s /q "dist\BLF_Analyzer_onedir"
if exist "dist" rmdir /s /q "dist"
if exist "build" rmdir /s /q "build"
if exist "BLF_Analyzer_onedir.spec" del /f /q "BLF_Analyzer_onedir.spec"

echo.
echo [OK] Build complete: Create_onedir\BLF_Analyzer_onedir.exe + Create_onedir\_internal\
pause
