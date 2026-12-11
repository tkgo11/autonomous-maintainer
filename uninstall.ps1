[CmdletBinding(SupportsShouldProcess, ConfirmImpact='High')]
param(
    [ValidateSet('omx', 'standalone', 'both')]
    [string]$Variant = 'omx',
    [ValidateSet('user', 'project')]
    [string]$Scope = 'user',
    [string]$ProjectDir = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts/installer-common.ps1')

function Get-UninstallPlan {
    param([object[]]$Files)

    foreach ($File in $Files) {
        $Existing = Get-ManagedDestination $File.Target
        if ($null -ne $Existing) {
            [pscustomobject]@{
                File = $File
                Owned = (Test-PlainFile $Existing) -and (Get-PackageHash $File.Target) -eq $File.Checksum
            }
        }
    }
}

$SkillsRoot = Get-SkillsRoot $Scope $ProjectDir
$Checksums = Read-PackageChecksums $PSScriptRoot
$Files = @(Get-PackageFiles $PSScriptRoot $SkillsRoot $Variant $Checksums)

$Plan = @(Get-UninstallPlan $Files)
$Owned = @($Plan | Where-Object Owned)
$RemovalFailed = $false
if ($DryRun) {
    foreach ($Entry in $Owned) { Write-Host "dry-run: would remove $($Entry.File.Target)" }
} elseif ($Owned.Count -gt 0 -and $PSCmdlet.ShouldProcess($SkillsRoot, 'Remove verified managed skill package files')) {
    $LockPath = Enter-PackageLock $SkillsRoot
    try {
        $Plan = @(Get-UninstallPlan $Files)
        foreach ($Entry in $Plan | Where-Object Owned) {
            $File = $Entry.File
            $Existing = Get-ManagedDestination $File.Target
            if ($null -eq $Existing) { continue }
            if (-not (Test-PlainFile $Existing) -or (Get-PackageHash $File.Target) -ne $File.Checksum) {
                $Entry.Owned = $false
                continue
            }
            try {
                [IO.File]::Delete($File.Target)
                Write-Host "removed: $($File.Target)"
            } catch {
                $RemovalFailed = $true
                Write-Warning "Could not remove $($File.Target): $($_.Exception.Message)"
            }
        }
    } finally {
        Exit-PackageLock $LockPath
    }
}

$Unowned = @($Plan | Where-Object { -not $_.Owned })
foreach ($Entry in $Unowned) { Write-Warning "Preserved unowned or modified file: $($Entry.File.Target)" }
Write-PreservedPaths $Files
if ($Unowned.Count -gt 0 -or $RemovalFailed) { throw 'Some managed paths could not be safely removed.' }
if ($Plan.Count -eq 0) { Write-Host "No matching managed files found under $SkillsRoot" }
