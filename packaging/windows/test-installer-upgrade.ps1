# Upgrades the newest published release to the candidate installer: the path
# the in-app updater takes for current installations.
param(
    [Parameter(Mandatory = $true)]
    [string]$Version
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$testRoot = Join-Path $root "build/upgrade-smoke"
$legacyRepository = "KaiPressmar/face-manager"
$registryPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{0E1A7413-4FD3-4A24-A59A-3A4B359EA5D0}_is1"
$savedDataDirectory = $env:FACE_MANAGER_DATA_DIR

function Invoke-Setup {
    param([string]$Path, [string[]]$ExtraArguments = @())
    $arguments = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") + $ExtraArguments
    $process = Start-Process -FilePath $Path -ArgumentList $arguments -PassThru
    if (-not $process.WaitForExit(300000)) {
        $process.Kill($true)
        throw "Windows setup did not finish in five minutes: $Path"
    }
    return $process.ExitCode
}

function Get-FileDigest {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-UpgradeTiming {
    param([string]$Fixture, [string]$Phase, [Diagnostics.Stopwatch]$Timer)
    $Timer.Stop()
    Write-Host ("Upgrade timing [{0}] {1}: {2:F2} s" -f $Fixture, $Phase, $Timer.Elapsed.TotalSeconds)
}

$createLibrary = @'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("CREATE TABLE library_probe (label TEXT NOT NULL)")
    connection.execute("INSERT INTO library_probe VALUES ('Existing library')")
'@
$verifyLibrary = @'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    assert connection.execute("SELECT label FROM library_probe").fetchall() == [("Existing library",)]
'@

function Get-PreviousReleaseVersion {
    param([string]$CandidateVersion)
    # The newest published release older than the candidate is the upgrade
    # path that the in-app updater takes for current installations.
    $candidate = [version]$CandidateVersion
    $releases = (gh api "repos/$legacyRepository/releases?per_page=100") -join "`n" | ConvertFrom-Json
    $versions = foreach ($release in $releases) {
        if ($release.draft -or $release.prerelease -or $release.tag_name -notmatch '^v(\d+\.\d+\.\d+)$') {
            continue
        }
        $releaseVersion = $release.tag_name.Substring(1)
        if ([version]$releaseVersion -lt $candidate -and
            @($release.assets.name) -contains "FaceManager-Setup-$releaseVersion.exe") {
            [version]$releaseVersion
        }
    }
    $previous = $versions | Sort-Object -Descending | Select-Object -First 1
    if ($null -eq $previous) {
        throw "No published Windows installer older than $CandidateVersion was found."
    }
    return $previous.ToString()
}

$legacyVersion = Get-PreviousReleaseVersion $Version
Write-Host "Previous published release: $legacyVersion"
$legacyName = "FaceManager-Setup-$legacyVersion.exe"
$fixtureRoot = Join-Path $testRoot $legacyVersion
$installDirectory = Join-Path $fixtureRoot "Face Manager custom directory"
New-Item -ItemType Directory -Path $fixtureRoot -Force | Out-Null

$timer = [Diagnostics.Stopwatch]::StartNew()
gh release download "v$legacyVersion" --repo $legacyRepository --dir $fixtureRoot `
    --pattern $legacyName --pattern "$legacyName.sha256"
$legacyPath = Join-Path $fixtureRoot $legacyName
$legacyDigest = Get-FileDigest $legacyPath
$expectedChecksum = "$legacyDigest  $legacyName"
$downloadedChecksum = Get-Content -LiteralPath "$legacyPath.sha256" -Raw
Write-UpgradeTiming $legacyName "Download and verify fixture" $timer
if ($downloadedChecksum.TrimEnd() -cne $expectedChecksum) {
    throw "The published Windows fixture checksum does not match $legacyName."
}

$log = Join-Path $fixtureRoot "setup.log"
$candidate = Join-Path $root "dist/FaceManager-Setup-$Version.exe"
$liveApp = Join-Path $installDirectory "FaceManager.exe"
$madeDefaultData = $false
try {
    $env:FACE_MANAGER_DATA_DIR = $null
    $dataDirectory = Join-Path $env:LOCALAPPDATA "FaceManager"
    if (Test-Path -LiteralPath $dataDirectory) {
        throw "The isolated runner already has a default Face Manager data folder."
    }
    New-Item -ItemType Directory -Path $dataDirectory | Out-Null
    $madeDefaultData = $true
    $database = Join-Path $dataDirectory "database.sqlite"

    $timer.Restart()
    $legacyExit = Invoke-Setup $legacyPath @("/DIR=`"$installDirectory`"")
    Write-UpgradeTiming $legacyName "Install legacy version" $timer
    if ($legacyExit -ne 0) {
        throw "Installing $legacyName failed with exit code $legacyExit."
    }
    & python -c $createLibrary $database
    $priorDatabaseDigest = Get-FileDigest $database

    $timer.Restart()
    $upgradeExit = Invoke-Setup $candidate @("/LOG=`"$log`"")
    Write-UpgradeTiming $legacyName "Install candidate" $timer
    if ($upgradeExit -ne 0) {
        throw "Upgrading from $legacyName failed with exit code $upgradeExit."
    }
    $record = Get-ItemProperty -LiteralPath $registryPath
    if ($record.DisplayVersion -ne $Version -or $record.InstallLocation.TrimEnd('\') -ne $installDirectory -or
        (Get-Item -LiteralPath $liveApp).VersionInfo.ProductVersion -ne $Version -or
        -not (Test-Path (Join-Path $installDirectory "_internal-$Version"))) {
        throw "The upgrade did not replace the app and install the new runtime in its existing installation directory."
    }
    if (Test-Path (Join-Path $installDirectory "_internal-$legacyVersion")) {
        throw "The successful setup left the previous versioned runtime with the default library configuration."
    }
    if ((Get-FileDigest $database) -ne $priorDatabaseDigest) {
        throw "Setup modified the original library from $legacyName."
    }
    $backupDirectory = Join-Path $dataDirectory "update-backups"
    $snapshot = Get-ChildItem -LiteralPath $backupDirectory -Filter "database-$legacyVersion-*.sqlite" |
        Select-Object -First 1
    if ($null -eq $snapshot) {
        throw "Setup did not generate a recoverable pre-upgrade library backup."
    }
    & python -c $verifyLibrary $snapshot.FullName

    $runtimeReport = Join-Path $fixtureRoot "runtime.txt"
    $timer.Restart()
    $process = Start-Process -FilePath $liveApp -ArgumentList "--check-runtime `"$runtimeReport`"" -PassThru
    if (-not $process.WaitForExit(120000)) {
        $process.Kill($true)
        throw "Installed runtime check timed out on the upgrade from $legacyName."
    }
    Write-UpgradeTiming $legacyName "Check installed runtime" $timer
    $report = if (Test-Path -LiteralPath $runtimeReport) { Get-Content -LiteralPath $runtimeReport -Raw } else { "No runtime report" }
    if ($process.ExitCode -ne 0 -or $report -notlike "Face Manager $Version,* CPU inference passed. Photo source recovery passed.*") {
        throw "The upgraded runtime from $legacyName did not pass its runtime check: $report"
    }
    Write-Host "Upgraded $legacyName in place and verified the original library, backup and installed runtime."
} catch {
    if (Test-Path -LiteralPath $log) {
        Get-Content -LiteralPath $log -Tail 60 | Write-Host
    }
    throw
} finally {
    $timer.Restart()
    $uninstaller = Join-Path $installDirectory "unins000.exe"
    if ((Test-Path -LiteralPath $uninstaller) -and (Invoke-Setup $uninstaller) -ne 0) {
        throw "Uninstalling the fixture at $installDirectory failed."
    }
    if ($madeDefaultData) {
        Remove-Item -LiteralPath $dataDirectory -Recurse -Force
    }
    Remove-Item -LiteralPath $fixtureRoot -Recurse -Force
    Write-UpgradeTiming $legacyName "Clean up fixture" $timer
    $env:FACE_MANAGER_DATA_DIR = $savedDataDirectory
}
