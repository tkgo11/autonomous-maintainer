[CmdletBinding()]
param(
    [ValidateSet('omx', 'standalone', 'both')]
    [string]$Variant = 'omx',
    [ValidateSet('user', 'project')]
    [string]$Scope = 'user',
    [string]$ProjectDir = '',
    [switch]$Force,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts/installer-common.ps1')

function Get-InstallPlan {
    param([object[]]$Files)

    $Conflict = $false
    foreach ($File in $Files) {
        $Existing = Get-ManagedDestination $File.Target
        if ($null -eq $Existing) {
            $File
        } elseif (-not (Test-PlainFile $Existing) -or (Get-PackageHash $File.Target) -ne $File.Checksum) {
            Write-Warning "Preserved unowned or modified file: $($File.Target)"
            $Conflict = $true
        }
    }
    if ($Conflict) { throw 'Installation stopped because existing files did not match CHECKSUMS.txt.' }
}

function Stage-PackageFile {
    param($File, [Collections.Generic.List[object]]$StagedFiles)

    $Parent = [IO.Path]::GetDirectoryName($File.Target)
    Assert-PlainDirectoryPath $Parent
    $TempPath = [IO.Path]::Combine($Parent, '.autonomous-maintainer-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $Stream = [IO.File]::Open($TempPath, [IO.FileMode]::CreateNew)
    $Entry = [pscustomobject]@{ File = $File; Path = $TempPath }
    $StagedFiles.Add($Entry)
    try {
        Assert-PlainDirectoryPath ([IO.Path]::GetDirectoryName($File.Source))
        if (-not (Test-PlainFile (Get-PathItem $File.Source))) {
            throw "Missing or unsafe package file: $($File.Source)"
        }
        $Source = [IO.File]::OpenRead($File.Source)
        try { $Source.CopyTo($Stream) } finally { $Source.Dispose() }
    } finally {
        $Stream.Dispose()
    }
    if ((Get-PackageHash $TempPath) -ne $File.Checksum) {
        throw "Staged package checksum mismatch: $($File.Source)"
    }
}

function Publish-PackageFile {
    param($Entry, [Collections.Generic.List[object]]$Published)

    $File = $Entry.File
    if ($null -ne (Get-ManagedDestination $File.Target)) {
        throw "Destination appeared during installation: $($File.Target)"
    }

    # Both paths share a parent. File.Move without overwrite publishes the
    # staged file without clobbering an existing directory entry.
    [IO.File]::Move($Entry.Path, $File.Target)
    $Published.Add($File)
    $Entry.Path = $null
    if ((Get-PackageHash $File.Target) -ne $File.Checksum) {
        throw "Post-install checksum mismatch: $($File.Target)"
    }
}

$SkillsRoot = Get-SkillsRoot $Scope $ProjectDir
$Checksums = Read-PackageChecksums $PSScriptRoot
$Files = @(Get-PackageFiles $PSScriptRoot $SkillsRoot $Variant $Checksums)

$Python = Get-Command python3 -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $Python) { $Python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 }
if ($Python) {
    $null = Get-VerifiedSourceHash $PSScriptRoot 'scripts/validate_skill.py' $Checksums
    $Validator = Join-Path $PSScriptRoot 'scripts/validate_skill.py'
    foreach ($File in $Files | Where-Object Relative -eq 'SKILL.md') {
        & $Python.Source $Validator $File.Source
        if ($LASTEXITCODE -ne 0) { throw 'Skill package validation failed.' }
    }
} else {
    Write-Warning 'Python 3 was not found; skipping structural validation.'
}

if ($Force) { Write-Warning '-Force is deprecated. The checksum ownership rule always applies.' }
Write-PreservedPaths $Files
$Plan = @(Get-InstallPlan $Files)
if ($Plan.Count -eq 0) {
    Write-Host "Already installed and up to date under $SkillsRoot"
    return
}
if ($DryRun) {
    foreach ($File in $Plan) { Write-Host "dry-run: would install $($File.Target)" }
    return
}

$Created = [Collections.Generic.List[string]]::new()
$Published = [Collections.Generic.List[object]]::new()
$StagedFiles = [Collections.Generic.List[object]]::new()
$LockPath = $null
$Succeeded = $false
try {
    New-PackageDirectory $SkillsRoot $Created
    $LockPath = Enter-PackageLock $SkillsRoot
    foreach ($File in @(Get-InstallPlan $Files)) {
        New-PackageDirectory ([IO.Path]::GetDirectoryName($File.Target)) $Created
        Stage-PackageFile $File $StagedFiles
    }
    foreach ($Entry in $StagedFiles) {
        Publish-PackageFile $Entry $Published
    }
    $Succeeded = $true
} finally {
    if (-not $Succeeded) {
        for ($Index = $Published.Count - 1; $Index -ge 0; $Index--) {
            $File = $Published[$Index]
            try {
                $Current = Get-ManagedDestination $File.Target
                if ((Test-PlainFile $Current) -and (Get-PackageHash $File.Target) -eq $File.Checksum) {
                    [IO.File]::Delete($File.Target)
                } elseif ($null -ne $Current) {
                    Write-Warning "Rollback preserved unowned or modified file: $($File.Target)"
                }
            } catch {
                Write-Warning "Could not roll back $($File.Target): $($_.Exception.Message)"
            }
        }
    }
    foreach ($Entry in $StagedFiles) {
        if ($Entry.Path) {
            try {
                Assert-PlainDirectoryPath ([IO.Path]::GetDirectoryName($Entry.Path))
                [IO.File]::Delete($Entry.Path)
            } catch {
                Write-Warning "Could not clean up $($Entry.Path): $($_.Exception.Message)"
            }
        }
    }
    try {
        if ($LockPath) { Exit-PackageLock $LockPath }
    } finally {
        if (-not $Succeeded) {
            for ($Index = $Created.Count - 1; $Index -ge 0; $Index--) {
                Remove-EmptyPackageDirectory $Created[$Index]
            }
        }
    }
}

foreach ($File in $Published) { Write-Host "installed: $($File.Target)" }
if ($Published.Count -gt 0) { Write-Host 'next: start a new Codex session and inspect available skills' }
