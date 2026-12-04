param(
    [Parameter(Mandatory = $true)]
    [string]$Installer,
    [Parameter(Mandatory = $true)]
    [string]$Version
)

$ErrorActionPreference = "Stop"

if ($env:CI -ne "true") {
    throw "Run the clean installation smoke test on an isolated CI runner."
}

$installerPath = (Get-Item -LiteralPath $Installer).FullName
$fixtureRoot = Join-Path ([System.IO.Path]::GetTempPath()) "face-manager-smoke-$([guid]::NewGuid().ToString('N'))"
$installDirectory = Join-Path $fixtureRoot "Face Manager"
$reportPath = Join-Path $fixtureRoot "runtime.txt"
$savedDataDirectory = $env:FACE_MANAGER_DATA_DIR
New-Item -ItemType Directory -Path $fixtureRoot | Out-Null
$env:FACE_MANAGER_DATA_DIR = Join-Path $fixtureRoot "Test library"
$installed = $false

try {
    $setup = Start-Process -PassThru -Wait -FilePath $installerPath -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$installDirectory`""
    )
    if ($setup.ExitCode -ne 0) {
        throw "Windows installer smoke test failed with exit code $($setup.ExitCode)."
    }
    $installed = $true
    $app = Start-Process -PassThru -FilePath (Join-Path $installDirectory "FaceManager.exe") `
        -ArgumentList "--check-runtime `"$reportPath`""
    if (-not $app.WaitForExit(120000)) {
        $app.Kill($true)
        throw "Installed Face Manager runtime check timed out."
    }
    $report = if (Test-Path -LiteralPath $reportPath) { Get-Content -LiteralPath $reportPath -Raw } else { "No runtime report" }
    if ($app.ExitCode -ne 0 -or $report -notlike "Face Manager $Version,* CPU inference passed. Photo source recovery passed.*") {
        throw "Installed Face Manager runtime check failed with exit code $($app.ExitCode): $report"
    }
    Write-Host $report
} finally {
    $env:FACE_MANAGER_DATA_DIR = $savedDataDirectory
    if ($installed) {
        $uninstaller = Start-Process -PassThru -Wait -FilePath (Join-Path $installDirectory "unins000.exe") `
            -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
        if ($uninstaller.ExitCode -ne 0) {
            throw "Uninstalling the clean smoke-test installation failed with exit code $($uninstaller.ExitCode)."
        }
    }
    Remove-Item -LiteralPath $fixtureRoot -Recurse -Force
}
