# Build dist\Pricer.exe: one self-contained file, no Python needed to run it.
# Usage (from the repo folder):  powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
# Add -Shortcut to also put a "Pricer" shortcut on your Desktop.
param([switch]$Shortcut)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Pick Python 3.10+ via the py launcher (prefers 3.14, the newest PyInstaller-supported release here).
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "The Python launcher (py) was not found. Install Python 3.10+ from python.org."
}
$py = $null
foreach ($v in "3.14", "3.13", "3.12", "3.11", "3.10") {
    # A missing version writes to stderr; with "Stop" that would abort the script instead of trying the next one.
    $ErrorActionPreference = "Continue"
    & py "-$v" -c "import tkinter" 2>$null | Out-Null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = "Stop"
    if ($ok) { $py = @("py", "-$v"); break }
}
if (-not $py) { throw "Python 3.10+ with tkinter not found. Install it from python.org." }
Write-Host "Using Python $($py[1])"

# Isolated build environment so nothing is installed into your main Python.
if (-not (Test-Path ".build-venv\Scripts\python.exe")) { & $py[0] $py[1] -m venv .build-venv }
$vpy = Join-Path $root ".build-venv\Scripts\python.exe"
& $vpy -m pip install --quiet --upgrade pip
& $vpy -m pip install --quiet pyinstaller
& $vpy -m pip install --quiet -e .

& $vpy -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name Pricer `
    --add-data "$root\pricer\schema.sql;pricer" `
    --add-data "$root\pricer\scan\data;pricer\scan\data" `
    --add-data "$root\pricer\scan\web;pricer\scan\web" `
    --collect-submodules pricer `
    --exclude-module numpy --exclude-module PIL `
    --distpath dist --workpath build --specpath build `
    packaging\pricer_app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = Join-Path $root "dist\Pricer.exe"
Write-Host "Built $exe"

if ($Shortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path $desktop "Pricer.lnk"))
    $lnk.TargetPath = $exe
    $lnk.WorkingDirectory = Split-Path $exe
    $lnk.Description = "Pricer - MTG and FaB store prices"
    $lnk.Save()
    Write-Host "Desktop shortcut created"
}
