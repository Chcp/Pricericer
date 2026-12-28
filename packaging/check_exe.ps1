# Check a new dist\Pricer.exe before it takes the place of the one in use: it has to open and to carry the whole scan page.
# Usage (from the repo folder):  powershell -ExecutionPolicy Bypass -File packaging\check_exe.ps1
# It works on an empty database in a temporary folder, and stops only the program it started itself.
param([string]$Exe, [int]$Seconds = 90)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Exe) { $Exe = Join-Path $root "dist\Pricer.exe" }

$room = Join-Path ([IO.Path]::GetTempPath()) ("pricer-check-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory $room | Out-Null
$before = @{}
foreach ($name in "PRICER_HOME", "PRICER_WORKSPACE", "TEMP", "TMP") {
    $before[$name] = [Environment]::GetEnvironmentVariable($name)
    [Environment]::SetEnvironmentVariable($name, $room)
}

$app = $null
try {
    # The file unpacks itself and then starts a second process, which owns the window.
    $app = Start-Process -FilePath $Exe -PassThru
    $title = $null
    for ($i = 0; $i -lt $Seconds -and -not $title; $i++) {
        Start-Sleep -Seconds 1
        if ($app.HasExited) { throw "The program stopped by itself with code $($app.ExitCode)." }
        $second = Get-CimInstance Win32_Process -Filter "ParentProcessId = $($app.Id)" | Select-Object -First 1
        if ($second) { $title = (Get-Process -Id $second.ProcessId -ErrorAction SilentlyContinue).MainWindowTitle }
    }
    if ($title -ne "Pricer") { throw "No Pricer window after $i seconds, but '$title'." }
    Write-Host "It opens: the window was there after $i seconds."

    $unpacked = (Get-ChildItem $room -Directory -Filter "_MEI*" | Select-Object -First 1).FullName
    $files = foreach ($part in "data", "web") { Get-ChildItem (Join-Path $root "pricer\scan\$part") -File }
    foreach ($file in $files) {
        $copy = Join-Path $unpacked $file.FullName.Substring($root.Length + 1)
        if (-not (Test-Path $copy)) { throw "It lacks $($file.Name) of the scan page." }
        if ((Get-FileHash $copy).Hash -ne (Get-FileHash $file.FullName).Hash) { throw "Its $($file.Name) is another version." }
    }
    Write-Host "It carries all $(@($files).Count) files of the scan page."
}
finally {
    if ($app -and -not $app.HasExited) { & taskkill /PID $app.Id /T /F | Out-Null; $app.WaitForExit(10000) | Out-Null }
    foreach ($name in $before.Keys) { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
    Start-Sleep -Seconds 1
    Remove-Item $room -Recurse -Force -ErrorAction SilentlyContinue
}
