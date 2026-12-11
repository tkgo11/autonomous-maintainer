[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Temp = Join-Path ([IO.Path]::GetTempPath()) ('autonomous-maintainer-tests-' + [Guid]::NewGuid().ToString('N'))
$OriginalCodexRoot = $env:CODEX_HOME

function Invoke-PwshFile {
    param(
        [Parameter(Mandatory)]
        [string]$File,
        [string[]]$ScriptArgs = @(),
        [switch]$ExpectFailure,
        [string]$ExpectedMessage
    )

    $Output = & pwsh -NoLogo -NoProfile -NonInteractive -File $File @ScriptArgs 2>&1
    $ExitCode = $LASTEXITCODE
    $Output | ForEach-Object { Write-Host $_ }
    if ($ExpectFailure) {
        if ($ExitCode -eq 0) { throw "Expected failure from $File" }
    } elseif ($ExitCode -ne 0) {
        throw "$File failed with exit code $ExitCode"
    }
    if ($ExpectedMessage -and ($Output -join "`n") -notmatch [regex]::Escape($ExpectedMessage)) {
        throw "Expected output from $File to mention '$ExpectedMessage'"
    }
}

function Assert-FileEqual {
    param(
        [Parameter(Mandatory)]
        [string]$Expected,
        [Parameter(Mandatory)]
        [string]$Actual
    )

    if (-not (Test-Path -LiteralPath $Actual -PathType Leaf)) {
        throw "Expected file was not created: $Actual"
    }
    $ExpectedHash = (Get-FileHash -LiteralPath $Expected -Algorithm SHA256).Hash
    $ActualHash = (Get-FileHash -LiteralPath $Actual -Algorithm SHA256).Hash
    if ($ExpectedHash -ne $ActualHash) {
        throw "File content mismatch: $Actual"
    }
}

function Assert-Package {
    param(
        [Parameter(Mandatory)]
        [string]$SourceDir,
        [Parameter(Mandatory)]
        [string]$TargetDir
    )

    foreach ($Rel in @('SKILL.md', 'agents/openai.yaml', 'assets/icon.svg')) {
        Assert-FileEqual -Expected (Join-Path $SourceDir $Rel) -Actual (Join-Path $TargetDir $Rel)
    }
}

function Assert-PackageRemoved {
    param([Parameter(Mandatory)][string]$TargetDir)

    foreach ($Rel in @('SKILL.md', 'agents/openai.yaml', 'assets/icon.svg')) {
        $Target = Join-Path $TargetDir $Rel
        if (Test-Path -LiteralPath $Target) {
            throw "Managed package file survived uninstall: $Target"
        }
    }
}

function New-PackageFixture {
    param([Parameter(Mandatory)][string]$Name)

    $PackageDir = Join-Path $Temp $Name
    New-Item -ItemType Directory -Path $PackageDir | Out-Null
    foreach ($Entry in @('install.ps1', 'uninstall.ps1', 'CHECKSUMS.txt', 'SKILL.md', 'agents', 'assets', 'standalone', 'scripts')) {
        Copy-Item -LiteralPath (Join-Path $Root $Entry) -Destination $PackageDir -Recurse
    }
    return $PackageDir
}

try {
    $env:CODEX_HOME = Join-Path $Temp 'home/.codex'
    New-Item -ItemType Directory -Path (Join-Path $Temp 'home') -Force | Out-Null

    $Install = Join-Path $Root 'install.ps1'
    $Uninstall = Join-Path $Root 'uninstall.ps1'
    $StandaloneSource = Join-Path $Root 'standalone'

    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'invalid') -ExpectFailure
    foreach ($Script in @($Install, $Uninstall)) {
        Invoke-PwshFile -File $Script -ScriptArgs @('-Variant', '../omx') -ExpectFailure
    }

    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'omx', '-Scope', 'user')
    $OmxUserDir = Join-Path $env:CODEX_HOME 'skills/autonomous-maintainer'
    $OmxUserFile = Join-Path $OmxUserDir 'SKILL.md'
    Assert-Package -SourceDir $Root -TargetDir $OmxUserDir
    $OriginalWriteTime = [DateTime]::new(2020, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
    [IO.File]::SetLastWriteTimeUtc($OmxUserFile, $OriginalWriteTime)
    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'omx', '-Scope', 'user')
    if ([IO.File]::GetLastWriteTimeUtc($OmxUserFile) -ne $OriginalWriteTime) {
        throw 'Repeat install rewrote an unchanged managed file'
    }

    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'standalone', '-Scope', 'user')
    $StandaloneUserDir = Join-Path $env:CODEX_HOME 'skills/autonomous-maintainer-standalone'
    Assert-Package -SourceDir $StandaloneSource -TargetDir $StandaloneUserDir
    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'standalone', '-Scope', 'user')

    $OmxMetadata = Join-Path $OmxUserDir 'agents/openai.yaml'
    $OmxIcon = Join-Path $OmxUserDir 'assets/icon.svg'
    Add-Content -LiteralPath $OmxMetadata -Value '# local modification'
    $EditedHash = (Get-FileHash -LiteralPath $OmxMetadata -Algorithm SHA256).Hash
    Remove-Item -LiteralPath $OmxIcon
    foreach ($InstallOptions in @(@(), @('-Force'))) {
        Invoke-PwshFile -File $Install -ScriptArgs (@('-Variant', 'omx', '-Scope', 'user') + $InstallOptions) -ExpectFailure
        if ((Get-FileHash -LiteralPath $OmxMetadata -Algorithm SHA256).Hash -ne $EditedHash) {
            throw 'Install modified a conflicting metadata file'
        }
        if (Test-Path -LiteralPath $OmxIcon) { throw 'Conflicting install partially restored the package' }
    }
    if (Get-ChildItem -LiteralPath $OmxUserDir -Recurse -Filter '*.backup-*') {
        throw 'Conflicting install created an unmanaged backup'
    }
    Invoke-PwshFile -File $Uninstall -ScriptArgs @('-Variant', 'omx', '-Scope', 'user', '-Confirm:$false') `
        -ExpectFailure -ExpectedMessage 'openai.yaml'
    if ((Get-FileHash -LiteralPath $OmxMetadata -Algorithm SHA256).Hash -ne $EditedHash) {
        throw 'Uninstall altered conflicting metadata'
    }
    if (Test-Path -LiteralPath $OmxUserFile) { throw 'Uninstall skipped an unchanged managed skill file' }
    Remove-Item -LiteralPath $OmxMetadata
    Invoke-PwshFile -File $Install -ScriptArgs @('-Variant', 'omx', '-Scope', 'user')

    $LegacyProject = Join-Path $Temp 'legacy-project'
    $LegacyTarget = Join-Path $LegacyProject '.codex/skills/autonomous-maintainer-standalone'
    New-Item -ItemType Directory -Path $LegacyTarget -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $StandaloneSource 'SKILL.md') -Destination (Join-Path $LegacyTarget 'SKILL.md')
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'standalone', '-Scope', 'project', '-ProjectDir', $LegacyProject
    )
    Assert-Package -SourceDir $StandaloneSource -TargetDir $LegacyTarget

    $DryProject = Join-Path $Temp 'dry-project'
    New-Item -ItemType Directory -Path $DryProject -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'standalone', '-Scope', 'project', '-ProjectDir', $DryProject, '-DryRun'
    )
    $DryTarget = Join-Path $DryProject '.codex/skills/autonomous-maintainer-standalone'
    if (Test-Path -LiteralPath (Join-Path $DryTarget 'SKILL.md')) { throw 'Dry-run unexpectedly created SKILL.md' }
    if (Test-Path -LiteralPath (Join-Path $DryTarget 'agents/openai.yaml')) { throw 'Dry-run unexpectedly created metadata' }

    $PathValidationDir = Join-Path $Temp 'path-validation/subdir'
    New-Item -ItemType Directory -Path $PathValidationDir -Force | Out-Null
    $TraversalRoot = [IO.Path]::Combine($PathValidationDir, '..')
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Scope', 'project', '-ProjectDir', $TraversalRoot, '-DryRun'
    ) -ExpectFailure
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Scope', 'project', '-ProjectDir', $TraversalRoot, '-DryRun', '-Confirm:$false'
    ) -ExpectFailure

    # Refuse symlinked .codex and skills parent directories on Unix.
    if (-not $IsWindows) {
        foreach ($LinkedAncestor in @('.codex', '.codex/skills')) {
            $CaseName = $LinkedAncestor.Replace('/', '-').Replace('.', '')
            $LinkedProject = Join-Path $Temp ("linked-" + $CaseName)
            $ExternalTarget = Join-Path $Temp ("external-" + $CaseName)
            New-Item -ItemType Directory -Path $LinkedProject, $ExternalTarget -Force | Out-Null
            if ($LinkedAncestor -eq '.codex/skills') {
                New-Item -ItemType Directory -Path (Join-Path $LinkedProject '.codex') -Force | Out-Null
            }
            New-Item -ItemType SymbolicLink -Path (Join-Path $LinkedProject $LinkedAncestor) -Target $ExternalTarget | Out-Null
            Invoke-PwshFile -File $Install -ScriptArgs @(
                '-Scope', 'project', '-ProjectDir', $LinkedProject
            ) -ExpectFailure
            Invoke-PwshFile -File $Uninstall -ScriptArgs @(
                '-Scope', 'project', '-ProjectDir', $LinkedProject, '-Confirm:$false'
            ) -ExpectFailure
            if (Get-ChildItem -LiteralPath $ExternalTarget -Recurse -Filter 'SKILL.md') {
                throw "Linked ancestor allowed access outside the project: $LinkedAncestor"
            }
        }
    }

    $Project = Join-Path $Temp 'project'
    New-Item -ItemType Directory -Path $Project -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $Project
    )
    $OmxProjectDir = Join-Path $Project '.codex/skills/autonomous-maintainer'
    Assert-Package -SourceDir $Root -TargetDir $OmxProjectDir

    $StandaloneProjectDir = Join-Path $Project '.codex/skills/autonomous-maintainer-standalone'
    $PreexistingAgents = Join-Path $StandaloneProjectDir 'agents'
    New-Item -ItemType Directory -Path $PreexistingAgents -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'standalone', '-Scope', 'project', '-ProjectDir', $Project
    )
    Assert-Package -SourceDir $StandaloneSource -TargetDir $StandaloneProjectDir

    Set-Content -LiteralPath (Join-Path $StandaloneProjectDir 'user-note.txt') -Value 'keep me'
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'standalone', '-Scope', 'project', '-ProjectDir', $Project, '-Confirm:$false'
    )
    Assert-PackageRemoved -TargetDir $StandaloneProjectDir
    if (-not (Test-Path -LiteralPath (Join-Path $StandaloneProjectDir 'user-note.txt') -PathType Leaf)) {
        throw 'Uninstaller removed an unexpected user file'
    }
    if (-not (Test-Path -LiteralPath $PreexistingAgents -PathType Container)) {
        throw 'Uninstall removed a preexisting directory'
    }

    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $Project, '-Confirm:$false'
    )
    Assert-PackageRemoved -TargetDir $OmxProjectDir

    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'standalone', '-Scope', 'user', '-Confirm:$false'
    )
    Assert-PackageRemoved -TargetDir $StandaloneUserDir

    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'user', '-Confirm:$false'
    )
    Assert-PackageRemoved -TargetDir $OmxUserDir

    # Invalid scope and missing project directories must fail cleanly.
    Invoke-PwshFile -File $Install -ScriptArgs @('-Scope', 'invalid') -ExpectFailure
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'no-such-dir')
    ) -ExpectFailure

    # Uninstall reports a missing skill without removing anything.
    $EmptyProject = Join-Path $Temp 'empty-project'
    New-Item -ItemType Directory -Path $EmptyProject -Force | Out-Null
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $EmptyProject, '-Confirm:$false'
    )

    # Uninstall dry-run preserves managed files.
    $DryUninstall = Join-Path $Temp 'dry-uninstall-project'
    New-Item -ItemType Directory -Path $DryUninstall -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $DryUninstall
    )
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $DryUninstall, '-DryRun', '-Confirm:$false'
    )
    if (-not (Test-Path -LiteralPath (Join-Path $DryUninstall '.codex/skills/autonomous-maintainer/SKILL.md') -PathType Leaf)) {
        throw 'Dry-run uninstall removed SKILL.md'
    }

    # Non-interactive uninstall without -Confirm:$false refuses and preserves files.
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $DryUninstall
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $DryUninstall '.codex/skills/autonomous-maintainer/SKILL.md') -PathType Leaf)) {
        throw 'Unconfirmed uninstall removed SKILL.md'
    }

    # A SKILL.md identifying as a different skill is refused and preserved.
    $MismatchDir = Join-Path $Temp 'mismatch-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $MismatchDir -Force | Out-Null
    (Get-Content -LiteralPath (Join-Path $Root 'SKILL.md') -Raw) -replace '(?m)^name: autonomous-maintainer$', 'name: other-skill' |
        Set-Content -LiteralPath (Join-Path $MismatchDir 'SKILL.md')
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'mismatch-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $MismatchDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a mismatched skill'
    }

    # A frontmatter name alone does not authorize removal of changed bytes.
    $QuotedDir = Join-Path $Temp 'quoted-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path (Join-Path $QuotedDir 'agents'), (Join-Path $QuotedDir 'assets') -Force | Out-Null
    (Get-Content -LiteralPath (Join-Path $Root 'SKILL.md') -Raw) -replace '(?m)^name: autonomous-maintainer$', 'name: "autonomous-maintainer"' |
        Set-Content -LiteralPath (Join-Path $QuotedDir 'SKILL.md')
    Copy-Item -LiteralPath (Join-Path $Root 'agents/openai.yaml') -Destination (Join-Path $QuotedDir 'agents/openai.yaml')
    Copy-Item -LiteralPath (Join-Path $Root 'assets/icon.svg') -Destination (Join-Path $QuotedDir 'assets/icon.svg')
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'quoted-project'), '-Confirm:$false'
    ) -ExpectFailure -ExpectedMessage 'SKILL.md'
    if (-not (Test-Path -LiteralPath (Join-Path $QuotedDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a locally changed skill'
    }
    foreach ($Rel in @('agents/openai.yaml', 'assets/icon.svg')) {
        if (Test-Path -LiteralPath (Join-Path $QuotedDir $Rel)) {
            throw "Uninstaller skipped an unchanged managed sibling: $Rel"
        }
    }

    # An unclosed quoted name is refused (validator requires a matched pair).
    $UnclosedQuoteDir = Join-Path $Temp 'unclosed-quote-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $UnclosedQuoteDir -Force | Out-Null
    (Get-Content -LiteralPath (Join-Path $Root 'SKILL.md') -Raw) -replace '(?m)^name: autonomous-maintainer$', 'name: "autonomous-maintainer' |
        Set-Content -LiteralPath (Join-Path $UnclosedQuoteDir 'SKILL.md')
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'unclosed-quote-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $UnclosedQuoteDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a skill with an unclosed quoted name'
    }

    # A document without a closing frontmatter fence is refused even when a
    # name: line appears in the body.
    $UnclosedFenceDir = Join-Path $Temp 'unclosed-fence-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $UnclosedFenceDir -Force | Out-Null
    $Body = (Get-Content -LiteralPath (Join-Path $Root 'SKILL.md')) | Select-Object -Skip 4
    @('---', 'description: dangling', 'name: autonomous-maintainer') + $Body |
        Set-Content -LiteralPath (Join-Path $UnclosedFenceDir 'SKILL.md')
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'unclosed-fence-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $UnclosedFenceDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a skill without closing frontmatter fence'
    }

    # A closing fence with trailing content is refused.
    $DashExtraDir = Join-Path $Temp 'dash-extra-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $DashExtraDir -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $DashExtraDir 'SKILL.md'), "---`nname: autonomous-maintainer`n--- extra`n")
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'dash-extra-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $DashExtraDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a skill with trailing content on the closing fence'
    }

    # A UTF-8 BOM before the frontmatter is refused.
    $BomDir = Join-Path $Temp 'bom-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $BomDir -Force | Out-Null
    [IO.File]::WriteAllBytes(
        (Join-Path $BomDir 'SKILL.md'),
        [byte[]](0xEF, 0xBB, 0xBF) + [Text.Encoding]::UTF8.GetBytes("---`nname: autonomous-maintainer`ndescription: x`n---`n")
    )
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'bom-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $BomDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a BOM-prefixed skill'
    }

    # A differently-cased skill name is refused.
    $UpperDir = Join-Path $Temp 'upper-project/.codex/skills/autonomous-maintainer'
    New-Item -ItemType Directory -Path $UpperDir -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $UpperDir 'SKILL.md'), "---`nname: AUTONOMOUS-MAINTAINER`ndescription: x`n---`n")
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'upper-project'), '-Confirm:$false'
    ) -ExpectFailure
    if (-not (Test-Path -LiteralPath (Join-Path $UpperDir 'SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed a case-mismatched skill'
    }

    # -WhatIf previews without removing anything.
    $WhatIfProject = Join-Path $Temp 'whatif-project'
    New-Item -ItemType Directory -Path $WhatIfProject -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $WhatIfProject
    )
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', $WhatIfProject, '-WhatIf'
    )
    if (-not (Test-Path -LiteralPath (Join-Path $WhatIfProject '.codex/skills/autonomous-maintainer/SKILL.md') -PathType Leaf)) {
        throw 'Uninstaller removed files under -WhatIf'
    }

    # Both operations report a FIFO as a conflict without blocking on it.
    # (Unix only — mkfifo does not exist on Windows.)
    if (-not $IsWindows) {
        $FifoDir = Join-Path $Temp 'fifo-project/.codex/skills/autonomous-maintainer'
        New-Item -ItemType Directory -Path $FifoDir -Force | Out-Null
        & mkfifo (Join-Path $FifoDir 'SKILL.md')
        Invoke-PwshFile -File $Uninstall -ScriptArgs @(
            '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'fifo-project'), '-Confirm:$false'
        ) -ExpectFailure
        Invoke-PwshFile -File $Install -ScriptArgs @(
            '-Variant', 'omx', '-Scope', 'project', '-ProjectDir', (Join-Path $Temp 'fifo-project')
        ) -ExpectFailure
        if (-not (Test-Path -LiteralPath (Join-Path $FifoDir 'SKILL.md') -PathType Leaf)) {
            throw 'FIFO managed path disappeared'
        }
    }

    # A conflict in a later variant prevents either variant from changing.
    $PartialProject = Join-Path $Temp 'partial-project'
    New-Item -ItemType Directory -Path (Join-Path $PartialProject '.codex/skills') -Force | Out-Null
    New-Item -ItemType File -Path (Join-Path $PartialProject '.codex/skills/autonomous-maintainer-standalone') -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'both', '-Scope', 'project', '-ProjectDir', $PartialProject
    ) -ExpectFailure
    Assert-PackageRemoved -TargetDir (Join-Path $PartialProject '.codex/skills/autonomous-maintainer')

    # Both commands reject missing, mismatched, or unsafe manifest entries.
    $ManifestProject = Join-Path $Temp 'manifest-project'
    $ManifestEmptyProject = Join-Path $Temp 'manifest-empty-project'
    New-Item -ItemType Directory -Path $ManifestProject, $ManifestEmptyProject | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @('-Scope', 'project', '-ProjectDir', $ManifestProject)
    $ManifestTarget = Join-Path $ManifestProject '.codex/skills/autonomous-maintainer'
    foreach ($Case in @('missing', 'mismatched', 'invalid-path')) {
        $Fixture = New-PackageFixture -Name "package-$Case"
        $Manifest = Join-Path $Fixture 'CHECKSUMS.txt'
        $Lines = Get-Content -LiteralPath $Manifest
        $Lines = switch ($Case) {
            'missing' { $Lines | Where-Object { $_ -cnotmatch '  \./SKILL\.md$' } }
            'mismatched' { $Lines -creplace '^[a-f0-9]{64}  \./SKILL\.md$', ('0' * 64 + '  ./SKILL.md') }
            'invalid-path' { $Lines -creplace '  \./SKILL\.md$', '  ./agents/../SKILL.md' }
        }
        [IO.File]::WriteAllText($Manifest, ($Lines -join "`n") + "`n")
        Invoke-PwshFile -File (Join-Path $Fixture 'install.ps1') -ScriptArgs @(
            '-Scope', 'project', '-ProjectDir', $ManifestEmptyProject
        ) -ExpectFailure
        if (Get-ChildItem -LiteralPath $ManifestEmptyProject -Force) {
            throw "Install mutated destination with a $Case manifest entry"
        }
        Invoke-PwshFile -File (Join-Path $Fixture 'uninstall.ps1') -ScriptArgs @(
            '-Scope', 'project', '-ProjectDir', $ManifestProject, '-Confirm:$false'
        ) -ExpectFailure
        Assert-Package -SourceDir $Root -TargetDir $ManifestTarget
    }

    # An operational error after publishing files rolls back the complete install.
    $RollbackProject = Join-Path $Temp 'rollback-project'
    $RollbackDir = Join-Path $RollbackProject '.codex/skills/autonomous-maintainer'
    $RollbackAssets = Join-Path $RollbackDir 'assets'
    New-Item -ItemType Directory -Path $RollbackAssets -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $Root 'SKILL.md') -Destination $RollbackDir
    $RollbackNote = Join-Path $RollbackAssets 'user-note.txt'
    [IO.File]::WriteAllText($RollbackNote, 'keep me')
    $BeforeRollback = @(Get-ChildItem -LiteralPath $RollbackProject -Recurse -Force).FullName | Sort-Object
    $Harness = Join-Path $Temp 'fail-install.ps1'
    $FaultMarker = Join-Path $Temp 'checksum-fault-observed'
    @'
param([string]$Install, [string]$ProjectDir, [string]$FaultMarker)

$FaultPublishedPaths = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
$SkillDir = Join-Path $ProjectDir '.codex/skills/autonomous-maintainer'
$NewTargets = @((Join-Path $SkillDir 'agents/openai.yaml'), (Join-Path $SkillDir 'assets/icon.svg'))

function Get-FileHash {
    [CmdletBinding()]
    param([string]$LiteralPath, [string]$Algorithm)

    if ($LiteralPath -cin $NewTargets -and [IO.File]::Exists($LiteralPath) -and
        $FaultPublishedPaths.Add($LiteralPath) -and $FaultPublishedPaths.Count -eq 2) {
        [IO.File]::WriteAllText($FaultMarker, $LiteralPath)
        throw 'Injected checksum verification failure after publication'
    }
    Microsoft.PowerShell.Utility\Get-FileHash @PSBoundParameters
}

& $Install -Variant both -Scope project -ProjectDir $ProjectDir
'@ | Set-Content -LiteralPath $Harness
    Invoke-PwshFile -File $Harness -ScriptArgs @(
        '-Install', $Install, '-ProjectDir', $RollbackProject, '-FaultMarker', $FaultMarker
    ) -ExpectFailure -ExpectedMessage 'Injected checksum verification failure'
    if (-not (Test-Path -LiteralPath $FaultMarker -PathType Leaf)) {
        throw 'Rollback test did not reach publication of the second new file'
    }
    $AfterRollback = @(Get-ChildItem -LiteralPath $RollbackProject -Recurse -Force).FullName | Sort-Object
    if (($BeforeRollback -join "`n") -cne ($AfterRollback -join "`n")) {
        throw 'Failed install changed the set of files or directories present before install'
    }
    Assert-FileEqual -Expected (Join-Path $Root 'SKILL.md') -Actual (Join-Path $RollbackDir 'SKILL.md')
    if ([IO.File]::ReadAllText($RollbackNote) -cne 'keep me') {
        throw 'Rollback changed an unrelated file'
    }

    # A busy root prevents changes and its existing lock survives both commands.
    $LockedProject = Join-Path $Temp 'locked-project'
    New-Item -ItemType Directory -Path $LockedProject | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @('-Scope', 'project', '-ProjectDir', $LockedProject)
    $LockedSkills = Join-Path $LockedProject '.codex/skills'
    $LockFile = Join-Path $LockedSkills '.autonomous-maintainer.lock'
    [IO.File]::WriteAllText($LockFile, 'existing lock')
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'both', '-Scope', 'project', '-ProjectDir', $LockedProject
    ) -ExpectFailure -ExpectedMessage 'Cannot acquire package lock'
    Invoke-PwshFile -File $Uninstall -ScriptArgs @(
        '-Scope', 'project', '-ProjectDir', $LockedProject, '-Confirm:$false'
    ) -ExpectFailure -ExpectedMessage 'Cannot acquire package lock'
    if ([IO.File]::ReadAllText($LockFile) -cne 'existing lock') {
        throw 'Installer or uninstaller changed an existing lock'
    }
    Assert-Package -SourceDir $Root -TargetDir (Join-Path $LockedSkills 'autonomous-maintainer')
    if (Test-Path -LiteralPath (Join-Path $LockedSkills 'autonomous-maintainer-standalone')) {
        throw 'Installer published a variant while another operation held the lock'
    }

    # -Variant both installs and uninstalls each variant in one pass.
    $BothProject = Join-Path $Temp 'both-project'
    New-Item -ItemType Directory -Path $BothProject -Force | Out-Null
    Invoke-PwshFile -File $Install -ScriptArgs @(
        '-Variant', 'both', '-Scope', 'project', '-ProjectDir', $BothProject
    )
    Assert-Package -SourceDir $Root -TargetDir (Join-Path $BothProject '.codex/skills/autonomous-maintainer')
    Assert-Package -SourceDir $StandaloneSource -TargetDir (Join-Path $BothProject '.codex/skills/autonomous-maintainer-standalone')
    for ($Attempt = 0; $Attempt -lt 2; $Attempt++) {
        Invoke-PwshFile -File $Uninstall -ScriptArgs @(
            '-Variant', 'both', '-Scope', 'project', '-ProjectDir', $BothProject, '-Confirm:$false'
        )
    }
    Assert-PackageRemoved -TargetDir (Join-Path $BothProject '.codex/skills/autonomous-maintainer')
    Assert-PackageRemoved -TargetDir (Join-Path $BothProject '.codex/skills/autonomous-maintainer-standalone')

    Write-Host 'ok: PowerShell installer smoke tests passed'
} finally {
    $env:CODEX_HOME = $OriginalCodexRoot
    if (Test-Path -LiteralPath $Temp) {
        Remove-Item -LiteralPath $Temp -Recurse -Force
    }
}
