param([string]$InstallRoot)

$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$targetRoot = if ($InstallRoot) { (Resolve-Path -LiteralPath $InstallRoot).Path } else { $workspaceRoot }
$releaseDirectory = Join-Path $targetRoot 'dist'
$releasePath = Join-Path $releaseDirectory 'AccRe-CapCut-Manager-V4.3.exe'
$stagingDirectory = Join-Path $workspaceRoot 'build\release-staging'
$stagingPath = Join-Path $stagingDirectory 'AccRe-CapCut-Manager-V4.3.exe'
$backupDirectory = Join-Path $targetRoot 'data\release-backups'
$pythonPath = Join-Path $workspaceRoot '.venv\Scripts\python.exe'

function Get-InstalledReleaseHash {
    if (Test-Path -LiteralPath $releasePath -PathType Leaf) {
        (Get-FileHash -LiteralPath $releasePath).Hash
    }
}

$originalHash = Get-InstalledReleaseHash

function Assert-InstalledReleaseMatches {
    if ((Get-InstalledReleaseHash) -ne $originalHash) {
        throw 'The installed EXE was changed by another release. This candidate was not installed.'
    }
}

function Get-CleanBuildCommit {
    $commit = & git rev-parse --verify HEAD
    if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^(?:[a-f0-9]{40}|[a-f0-9]{64})$') {
        throw 'Could not resolve the source commit.'
    }
    $changes = @(& git status --porcelain --untracked-files=normal)
    if ($LASTEXITCODE -ne 0 -or $changes.Count -ne 0) {
        throw 'Commit the release source changes before building.'
    }
    return $commit
}

function Get-WorkspaceAccReProcesses {
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'AccRe-CapCut-Manager%.exe'" |
        Where-Object {
            $_.ExecutablePath -eq $releasePath
        })
}

function Close-WorkspaceAccRe {
    $configurationPath = Join-Path $env:LOCALAPPDATA 'AccRe\CapCutManager\workspace.ini'
    $configurationBytes = $null
    if (Test-Path -LiteralPath $configurationPath) {
        $configurationBytes = [IO.File]::ReadAllBytes($configurationPath)
    }
    foreach ($item in @(Get-WorkspaceAccReProcesses)) {
        Write-Host "Closing AccRe PID $($item.ProcessId) at $($item.ExecutablePath)"
        $process = Get-Process -Id $item.ProcessId -ErrorAction SilentlyContinue
        if ($process) { $null = $process.CloseMainWindow() }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    while (@(Get-WorkspaceAccReProcesses).Count -gt 0) {
        if ([DateTime]::UtcNow -ge $deadline) {
            throw 'AccRe is still running after graceful close. The installed EXE has not been replaced.'
        }
        Start-Sleep -Milliseconds 500
    }
    if ($null -ne $configurationBytes) {
        [IO.File]::WriteAllBytes($configurationPath, $configurationBytes)
    }
}

function Invoke-ReleaseCheck([string]$executablePath, [string[]]$arguments) {
    $process = Start-Process -FilePath $executablePath -ArgumentList $arguments -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(60000)) {
        # Only the isolated process launched here and its children.
        & taskkill.exe /PID $process.Id /T /F | Out-Null
        throw "EXE timed out for $($arguments[0])."
    }
    $process.Refresh()
    if ($process.ExitCode -ne 0) {
        throw "EXE failed $($arguments[0]) with exit code $($process.ExitCode)."
    }
}

function Test-Release([string]$executablePath, [string]$buildCommit) {
    & $pythonPath (Join-Path $PSScriptRoot 'verify_release.py') $executablePath $buildCommit
    if ($LASTEXITCODE -ne 0) {
        throw 'EXE contents did not pass release verification.'
    }
    $versionReport = [IO.Path]::GetTempFileName()
    try {
        Invoke-ReleaseCheck $executablePath @('--version-info', ('"{0}"' -f $versionReport))
        $report = Get-Content -Raw -LiteralPath $versionReport | ConvertFrom-Json
        $hash = (Get-FileHash -LiteralPath $executablePath -Algorithm SHA256).Hash
        if ($report.commit -ne $buildCommit -or $report.sha256 -ne $hash) {
            throw 'The version reported by the EXE does not match the build commit and file hash.'
        }
        Write-Host "PASS --version-info on $executablePath"
    } finally {
        Remove-Item -LiteralPath $versionReport
    }
    foreach ($mode in @('--smoke-test', '--browser-smoke')) {
        Invoke-ReleaseCheck $executablePath @($mode)
        Write-Host "PASS $mode on $executablePath"
    }
}

Push-Location -LiteralPath $workspaceRoot
try {
    $buildCommit = Get-CleanBuildCommit
    Write-Host "Build commit $buildCommit"
    & $pythonPath -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Regression tests failed.' }

    if ((Get-CleanBuildCommit) -ne $buildCommit) {
        throw 'The source commit was changed while running regression.'
    }
    $buildStamp = Join-Path $workspaceRoot 'build\accre-build-commit.txt'
    New-Item -ItemType Directory -Path (Split-Path -Parent $buildStamp) -Force | Out-Null
    Set-Content -LiteralPath $buildStamp -Value $buildCommit -Encoding Ascii

    # Candidate uses the official filename before the installed binary is touched.
    $buildArguments = @(
        '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
        '--name', 'AccRe-CapCut-Manager-V4.3', '--icon', (Join-Path $workspaceRoot 'assets\accre.ico'),
        '--distpath', $stagingDirectory, '--workpath', 'build\release-work', '--specpath', 'build',
        '--collect-data', 'tzdata', '--collect-data', 'playwright',
        '--add-data', "${workspaceRoot}\assets\accre.ico:assets",
        '--add-data', "${workspaceRoot}\assets\capcut.ico:assets",
        '--add-data', "${buildStamp}:.", 'main.py'
    )
    & $pythonPath @buildArguments
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $stagingPath)) {
        throw 'Build failed. The installed EXE has not been replaced.'
    }

    Test-Release $stagingPath $buildCommit
    if ((Get-CleanBuildCommit) -ne $buildCommit) {
        throw 'The source commit was changed during build or candidate verification.'
    }
    Assert-InstalledReleaseMatches
    Close-WorkspaceAccRe
    $backupPath = $null
    if (Test-Path -LiteralPath $releasePath) {
        New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
        $backupName = 'AccRe-CapCut-Manager-V4.3-{0}-{1}.exe' -f (Get-Date -Format 'yyyyMMdd-HHmmss'),
            ([guid]::NewGuid().ToString('N').Substring(0, 8))
        $backupPath = Join-Path $backupDirectory $backupName
        Copy-Item -LiteralPath $releasePath -Destination $backupPath
        if ((Get-FileHash -LiteralPath $backupPath).Hash -ne (Get-FileHash -LiteralPath $releasePath).Hash) {
            throw 'EXE backup verification failed.'
        }
        Write-Host "Rollback backup $backupPath"
    }

    $replacementStarted = $false
    try {
        if (@(Get-WorkspaceAccReProcesses).Count -gt 0) {
            throw 'AccRe was restarted before replacement.'
        }
        Assert-InstalledReleaseMatches
        $replacementStarted = $true
        Copy-Item -LiteralPath $stagingPath -Destination $releasePath -Force
        if ((Get-FileHash -LiteralPath $stagingPath).Hash -ne (Get-FileHash -LiteralPath $releasePath).Hash) {
            throw 'Installed EXE verification failed.'
        }
        Test-Release $releasePath $buildCommit
    } catch {
        if ($replacementStarted -and $backupPath) {
            Close-WorkspaceAccRe
            Copy-Item -LiteralPath $backupPath -Destination $releasePath -Force
            Write-Host "Restored previous EXE from $backupPath"
        }
        throw
    }
    Write-Host "Updated official EXE $releasePath"
    Write-Host "SHA256 $((Get-FileHash -LiteralPath $releasePath -Algorithm SHA256).Hash)"
} finally {
    Pop-Location
}
