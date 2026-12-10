# Build Asari Desktop for Windows. Run in PowerShell from the project root:
#
#   py -3.13 -m venv .venv
#   .venv\Scripts\pip install -r requirements.txt
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#
# Produces:
#   dist\AsariDesktop\                                 the app folder (AsariDesktop.exe)
#   dist\AsariDesktop-<v>-windows-x64.zip              portable zip
#   dist\AsariDesktop-<v>-windows-x64-setup.exe        installer (needs Inno Setup 6:
#                                                      winget install JRSoftware.InnoSetup)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$py = ".venv\Scripts\python.exe"
$version = (& $py -c "import asari_desktop; print(asari_desktop.__version__)").Trim()

& $py packaging\make_icons.py
if ($LASTEXITCODE) { throw "make_icons failed" }
& $py -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\asari_desktop.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$zip = "dist\AsariDesktop-$version-windows-x64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\AsariDesktop -DestinationPath $zip

$iscc = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source,
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if ($iscc) {
    & $iscc "/DAppVersion=$version" packaging\installer.iss
    if ($LASTEXITCODE) { throw "Inno Setup failed" }
} else {
    Write-Warning "Inno Setup not found; skipped the installer. Install: winget install JRSoftware.InnoSetup"
}

""
"{0,6:N0} MB  dist\AsariDesktop\ (installed size)" -f ((Get-ChildItem dist\AsariDesktop -Recurse | Measure-Object Length -Sum).Sum / 1MB)
Get-ChildItem dist\*.zip, dist\*.exe -ErrorAction SilentlyContinue |
    ForEach-Object { "{0,6:N0} MB  {1}" -f ($_.Length / 1MB), $_.Name }
