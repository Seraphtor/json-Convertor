param(
    [string]$PythonExecutable = "python"
)

$ErrorActionPreference = "Stop"

$pythonPrefix = & $PythonExecutable -c "import sys; print(sys.prefix)"
if ($LASTEXITCODE -ne 0 -or -not $pythonPrefix) {
    throw "Unable to run Python: $PythonExecutable"
}
$pythonPrefix = $pythonPrefix.Trim()

$tclCandidates = @(
    (Join-Path $pythonPrefix "Library\lib\tcl8.6"),
    (Join-Path $pythonPrefix "tcl\tcl8.6")
)
$tkCandidates = @(
    (Join-Path $pythonPrefix "Library\lib\tk8.6"),
    (Join-Path $pythonPrefix "tcl\tk8.6")
)
$tclLibrary = $tclCandidates | Where-Object { Test-Path (Join-Path $_ "init.tcl") } | Select-Object -First 1
$tkLibrary = $tkCandidates | Where-Object { Test-Path (Join-Path $_ "tk.tcl") } | Select-Object -First 1
if (-not $tclLibrary -or -not $tkLibrary) {
    throw "This Python installation does not contain complete Tcl/Tk resources."
}

# Keep PyInstaller's probe unmodified, but pass the selected resources to a
# custom hook. Conda base and child environments can otherwise be mixed.
Remove-Item Env:TCL_LIBRARY -ErrorAction SilentlyContinue
Remove-Item Env:TK_LIBRARY -ErrorAction SilentlyContinue
$env:JSON_CONVERTER_TCL_LIBRARY = (Resolve-Path $tclLibrary).Path
$env:JSON_CONVERTER_TK_LIBRARY = (Resolve-Path $tkLibrary).Path

& $PythonExecutable -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is missing. Run: $PythonExecutable -m pip install -r requirements-dev.txt"
}

& $PythonExecutable -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --additional-hooks-dir "pyinstaller-hooks" `
    --name "JSON-Subtitle-Converter" `
    app.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

Write-Host "Build complete: dist\JSON-Subtitle-Converter.exe"
