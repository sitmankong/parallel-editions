param(
    [ValidateSet("core", "aligner", "full")]
    [string]$Target = "core",
    [string]$Python = "python",
    [string]$InnoCompiler = ""
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $Root
try {
    & $Python packaging\stage_assets.py
    if ($LASTEXITCODE -ne 0) { throw "Asset staging failed" }

    if ($Target -eq "core" -or $Target -eq "full") {
        & $Python -m PyInstaller --clean --noconfirm packaging\pyinstaller\core.spec
        if ($LASTEXITCODE -ne 0) { throw "Core packaging failed" }
    }
    if ($Target -eq "aligner" -or $Target -eq "full") {
        & $Python -m PyInstaller --clean --noconfirm packaging\pyinstaller\aligner.spec
        if ($LASTEXITCODE -ne 0) { throw "Alignment Engine packaging failed" }
    }

    if (-not $InnoCompiler) {
        $Candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
        )
        $InnoCompiler = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if ($InnoCompiler -and $Target -ne "aligner") {
        $InnoArgs = @("packaging\windows\ParallelEditions.iss")
        if ($Target -eq "full") { $InnoArgs = @("/DIncludeAligner=1") + $InnoArgs }
        & $InnoCompiler @InnoArgs
        if ($LASTEXITCODE -ne 0) { throw "Windows installer compilation failed" }
    } elseif (-not $InnoCompiler) {
        Write-Warning "Inno Setup not found; packaged folders are ready under dist\."
    }
} finally {
    Pop-Location
}
