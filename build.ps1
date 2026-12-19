# Genera dist\EpsonTool.exe (un solo archivo, sin consola). Requiere Python 3.10+.
# Cerrar EpsonTool antes: si estÃ¡ abierto, el .exe queda bloqueado y no se puede reemplazar.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (Get-Process EpsonTool -ErrorAction SilentlyContinue) { throw "EpsonTool.exe estÃ¡ abierto: cerralo y volvÃ© a correr build.ps1" }
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install --quiet --disable-pip-version-check pyinstaller
if ($LASTEXITCODE) { throw "FallÃ³ la instalaciÃ³n de PyInstaller" }
.\.venv\Scripts\python -m unittest discover -s tests
if ($LASTEXITCODE) { throw "Fallaron las pruebas" }
.\.venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed --name EpsonTool `
    --add-data "epson_tool\models_db.json;epson_tool" epson_gui.pyw
if ($LASTEXITCODE) { throw "FallÃ³ PyInstaller" }
Write-Host "Listo: dist\EpsonTool.exe"
