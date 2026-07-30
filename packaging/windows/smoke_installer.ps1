param(
    [Parameter(Mandatory = $true)]
    [string]$Installer,
    [switch]$IncludeAligner,
    [string]$InstallDir = "",
    [int]$Port = 18765
)

$ErrorActionPreference = "Stop"
$InstallerMatches = @(Resolve-Path -Path $Installer | Select-Object -ExpandProperty Path)
if ($InstallerMatches.Count -ne 1) {
    throw "Expected exactly one installer match, found $($InstallerMatches.Count): $Installer"
}
$Installer = $InstallerMatches[0]
if ($InstallDir) {
    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
} else {
    $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Parallel Editions"
}
$TempRoot = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$LibraryRoot = Join-Path $TempRoot ("parallel-editions-smoke-" + [guid]::NewGuid().ToString("N"))
$InstallLog = Join-Path $TempRoot ("parallel-editions-install-" + [guid]::NewGuid().ToString("N") + ".log")
$Components = if ($IncludeAligner) { "core,aligner" } else { "core" }
$CoreExe = Join-Path $InstallDir "Parallel Editions.exe"
$EngineExe = Join-Path $InstallDir "engine\ParallelEditionsAligner.exe"
$CoreProcess = $null

if (Test-Path -LiteralPath $InstallDir) {
    throw "Smoke-test install directory already exists: $InstallDir"
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Smoke-test port is already in use: $Port"
}

$InstallerArgs = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- " +
    "/DIR=`"$InstallDir`" /COMPONENTS=$Components /LOG=`"$InstallLog`""
$InstallProcess = Start-Process -FilePath $Installer -ArgumentList $InstallerArgs `
    -Wait -PassThru -WindowStyle Hidden
if ($InstallProcess.ExitCode -ne 0) {
    if (Test-Path -LiteralPath $InstallLog) {
        Get-Content -LiteralPath $InstallLog -Tail 100
    }
    throw "Installer exited with code $($InstallProcess.ExitCode)"
}

try {
    if (-not (Test-Path -LiteralPath $CoreExe)) {
        throw "Installed Core executable is missing"
    }
    if ((Test-Path -LiteralPath $EngineExe) -ne [bool]$IncludeAligner) {
        throw "Installed Alignment Engine does not match selected components"
    }

    if ($IncludeAligner) {
        $Capabilities = (& $EngineExe --capabilities | ConvertFrom-Json)
        if ($LASTEXITCODE -ne 0 -or $Capabilities.schema_version -ne 1) {
            throw "Installed Alignment Engine capability probe failed"
        }
    }

    $CoreProcess = Start-Process -FilePath $CoreExe -ArgumentList @(
        "--no-open-browser", "--port", "$Port", "--library-root", $LibraryRoot
    ) -PassThru -WindowStyle Hidden
    $Config = $null
    for ($Attempt = 0; $Attempt -lt 40; $Attempt++) {
        Start-Sleep -Milliseconds 250
        try {
            $Response = Invoke-WebRequest -UseBasicParsing `
                -Uri "http://127.0.0.1:$Port/api/config" -TimeoutSec 2
            $Config = $Response.Content | ConvertFrom-Json
            break
        } catch {
            if ($CoreProcess.HasExited) { break }
        }
    }
    if (-not $Config) { throw "Installed Core did not start" }
    if ([bool]$Config.alignment.available -ne [bool]$IncludeAligner) {
        throw "Core Alignment Engine discovery does not match installed components"
    }
    $CloudConfigPath = Join-Path $InstallDir "_internal\resources\cloud-config.json"
    if ((Test-Path -LiteralPath $CloudConfigPath) -and -not [bool]$Config.cloud.enabled) {
        throw "Installed Core did not load its packaged cloud configuration"
    }
    if ([bool]$Config.cloud.enabled) {
        $Providers = Invoke-RestMethod -UseBasicParsing `
            -Uri "http://127.0.0.1:$Port/api/cloud/auth/providers" -TimeoutSec 5
        if ($null -eq $Providers.providers.google -or $null -eq $Providers.providers.facebook) {
            throw "Installed Core social-provider probe failed"
        }
    }
} finally {
    if ($CoreProcess -and -not $CoreProcess.HasExited) {
        Stop-Process -Id $CoreProcess.Id -ErrorAction SilentlyContinue
    }
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -ErrorAction SilentlyContinue }

    $Uninstaller = Join-Path $InstallDir "unins000.exe"
    if (Test-Path -LiteralPath $Uninstaller) {
        $UninstallProcess = Start-Process -FilePath $Uninstaller -ArgumentList @(
            "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
        ) -Wait -PassThru -WindowStyle Hidden
        if ($UninstallProcess.ExitCode -ne 0) {
            throw "Uninstaller exited with code $($UninstallProcess.ExitCode)"
        }
    }
}

if (Test-Path -LiteralPath $InstallDir) {
    throw "Uninstaller left the application directory behind"
}
if (-not (Test-Path -LiteralPath (Join-Path $LibraryRoot "data\manifest.json"))) {
    throw "Uninstaller removed or failed to create the external library"
}

Remove-Item -LiteralPath $LibraryRoot -Recurse -Force
Remove-Item -LiteralPath $InstallLog -Force -ErrorAction SilentlyContinue
Write-Output "Installer smoke test passed (components: $Components)"
