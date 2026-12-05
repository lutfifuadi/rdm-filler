@echo off
cd /d "%~dp0"
echo ==================================================
echo   RDM Auto Filler - Build RDM_Auto_Filler.exe
echo ==================================================
echo.
echo Pastikan aplikasi RDM_Auto_Filler.exe sudah ditutup sebelum melanjutkan.
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -m PyInstaller --noconfirm RDM_Auto_Filler.spec
) else (
    python -m PyInstaller --noconfirm RDM_Auto_Filler.spec
)

if %errorlevel% neq 0 (
    echo.
    echo [GAGAL] Build gagal. Periksa pesan error di atas.
    pause
    exit /b %errorlevel%
)

echo.
echo [SUKSES] Build selesai! File EXE tersedia di:
echo   %~dp0dist\RDM_Auto_Filler.exe
echo.
pause
