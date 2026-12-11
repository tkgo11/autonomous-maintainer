# The release manifest authenticates bytes, never destination paths.
$ManagedFiles = @('SKILL.md', 'agents/openai.yaml', 'assets/icon.svg')
$PackageLockName = '.autonomous-maintainer.lock'

function Get-PathItem {
    param([string]$Path)
    try {
        Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    } catch [System.Management.Automation.ItemNotFoundException] {
        return $null
    }
}

function Assert-PlainDirectoryPath {
    param([string]$Path)

    $Parent = [IO.Path]::GetDirectoryName($Path)
    if ($Parent) { Assert-PlainDirectoryPath $Parent }
    $Item = Get-PathItem $Path
    if ($null -ne $Item -and
        ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint -or $Item -isnot [IO.DirectoryInfo])) {
        throw "Refusing symbolic-link, reparse-point, or non-directory path: $Path"
    }
}

function ConvertTo-InstallPath {
    param([string]$Path, [string]$BasePath)

    $Components = if ($IsWindows) { $Path -split '[/\\]' } else { $Path -split '/' }
    if ($Components -contains '..' -or ($Path -match '[\r\n]' -or (-not $IsWindows -and $Path.Contains('\')))) {
        throw "Refusing an installation root with unsafe path components: $Path"
    }
    if ($IsWindows) {
        $Relative = $Path -replace '^[A-Za-z]:', ''
        $WindowsComponents = ($Relative -split '[/\\]') | Where-Object { $_ -and $_ -ne '.' }
        if ($Path -match '^[/\\]{2}[?.][/\\]' -or
            ([IO.Path]::IsPathRooted($Path) -and -not [IO.Path]::IsPathFullyQualified($Path)) -or
            $WindowsComponents -match '[\x00-\x1f<>:"|?*]|[. ]$|^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)') {
            throw "Refusing an installation root with unsafe Windows path components: $Path"
        }
    }

    $FullPath = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($Path, $BasePath))
    Assert-PlainDirectoryPath $FullPath
    return $FullPath
}

function Get-SkillsRoot {
    param([string]$Scope, [string]$ProjectDir)

    $Location = Get-Location
    if ($Location.Provider.Name -ne 'FileSystem') {
        throw 'Run the installer and uninstaller from a filesystem location.'
    }
    if ($Scope -eq 'user') {
        $CodexRoot = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { [IO.Path]::Combine($HOME, '.codex') }
        $CodexRoot = ConvertTo-InstallPath $CodexRoot $Location.ProviderPath
    } else {
        if ([string]::IsNullOrEmpty($ProjectDir)) { $ProjectDir = '.' }
        $ProjectDir = ConvertTo-InstallPath $ProjectDir $Location.ProviderPath
        if ($null -eq (Get-PathItem $ProjectDir)) {
            throw "Project directory does not exist: $ProjectDir"
        }
        $CodexRoot = [IO.Path]::Combine($ProjectDir, '.codex')
    }

    $SkillsRoot = [IO.Path]::Combine($CodexRoot, 'skills')
    Assert-PlainDirectoryPath $SkillsRoot
    return $SkillsRoot
}

function Test-PlainFile {
    param([IO.FileSystemInfo]$Item)

    if ($Item -isnot [IO.FileInfo] -or
        $Item.Attributes -band ([IO.FileAttributes]::ReparsePoint -bor [IO.FileAttributes]::Device)) {
        return $false
    }
    if ($IsWindows) { return $true }

    # FileInfo also represents Unix FIFOs and sockets. Check the numeric
    # file mode before hashing, since opening a FIFO could block.
    $PSNativeCommandUseErrorActionPreference = $false
    $Mode = & stat -c %f -- $Item.FullName 2>$null
    if ($LASTEXITCODE -eq 0) {
        return ([Convert]::ToInt32($Mode, 16) -band 0xF000) -eq 0x8000
    }
    $Mode = & stat -f %p -- $Item.FullName 2>$null
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect file type: $($Item.FullName)" }
    return ([Convert]::ToInt32($Mode, 8) -band 0xF000) -eq 0x8000
}

function Get-PackageHash {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Read-PackageChecksums {
    param([string]$ReleaseRoot)

    Assert-PlainDirectoryPath $ReleaseRoot
    $Manifest = [IO.Path]::Combine($ReleaseRoot, 'CHECKSUMS.txt')
    if (-not (Test-PlainFile (Get-PathItem $Manifest))) {
        throw "Missing or unsafe checksum manifest: $Manifest"
    }

    $Entries = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
    $Content = [Text.UTF8Encoding]::new($false, $true).GetString([IO.File]::ReadAllBytes($Manifest))
    $LineNumber = 0
    foreach ($Line in ($Content -replace '\r?\n\z' -split '\r?\n')) {
        $LineNumber++
        $Entry = [regex]::Match($Line, '\A([0-9a-f]{64})  \./([A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*)\z')
        if (-not $Entry.Success) { throw "Malformed checksum manifest line $LineNumber." }
        $Relative = $Entry.Groups[2].Value
        $Segments = $Relative.Split('/')
        if ($Segments -contains '.' -or $Segments -contains '..' -or $Relative -ceq 'CHECKSUMS.txt') {
            throw "Unsafe checksum manifest path: $Relative"
        }
        if (-not $Entries.TryAdd($Relative, $Entry.Groups[1].Value)) {
            throw "Duplicate checksum manifest entry: $Relative"
        }
    }
    return $Entries
}

function Get-VerifiedSourceHash {
    param([string]$ReleaseRoot, [string]$Relative, $Checksums)

    if (-not $Checksums.ContainsKey($Relative)) {
        throw "Missing checksum manifest entry: $Relative"
    }
    $Source = Join-Path $ReleaseRoot $Relative
    Assert-PlainDirectoryPath ([IO.Path]::GetDirectoryName($Source))
    if (-not (Test-PlainFile (Get-PathItem $Source))) { throw "Missing or unsafe package file: $Source" }
    if ((Get-PackageHash $Source) -ne $Checksums[$Relative]) {
        throw "Package checksum mismatch: $Relative"
    }
    return $Checksums[$Relative]
}

function Get-PackageFiles {
    param([string]$ReleaseRoot, [string]$SkillsRoot, [string]$Variant, $Checksums)

    $Variants = if ($Variant -eq 'both') { @('omx', 'standalone') } else { @($Variant) }
    foreach ($Selected in $Variants) {
        $Name = if ($Selected -eq 'standalone') { 'autonomous-maintainer-standalone' } else { 'autonomous-maintainer' }
        $TargetDir = [IO.Path]::Combine($SkillsRoot, $Name)
        foreach ($Relative in $ManagedFiles) {
            $SourceRelative = if ($Selected -eq 'standalone') { "standalone/$Relative" } else { $Relative }
            [pscustomobject]@{
                Source = Join-Path $ReleaseRoot $SourceRelative
                Target = Join-Path $TargetDir $Relative
                TargetDir = $TargetDir
                Relative = $Relative
                Checksum = Get-VerifiedSourceHash $ReleaseRoot $SourceRelative $Checksums
            }
        }
    }
}

function Get-ManagedDestination {
    param([string]$Path)

    Assert-PlainDirectoryPath ([IO.Path]::GetDirectoryName($Path))
    $Item = Get-PathItem $Path
    if ($null -ne $Item -and $Item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing symbolic-link or reparse-point destination: $Path"
    }
    return $Item
}

function New-PackageDirectory {
    param([string]$Path, [Collections.Generic.List[string]]$Created)

    $Item = Get-PathItem $Path
    if ($null -ne $Item) {
        Assert-PlainDirectoryPath $Path
        return
    }

    New-PackageDirectory ([IO.Path]::GetDirectoryName($Path)) $Created
    try {
        New-Item -ItemType Directory -Path $Path -ErrorAction Stop | Out-Null
        $Created.Add($Path)
    } catch [IO.IOException] {
        # Another process may have created a shared ancestor meanwhile.
        if ($null -eq (Get-PathItem $Path)) { throw }
        Assert-PlainDirectoryPath $Path
    }
}

function Enter-PackageLock {
    param([string]$SkillsRoot)

    Assert-PlainDirectoryPath $SkillsRoot
    $LockPath = [IO.Path]::Combine($SkillsRoot, $PackageLockName)
    try {
        # CreateNew atomically claims an unused path without following links.
        [IO.File]::Open($LockPath, [IO.FileMode]::CreateNew).Dispose()
    } catch {
        throw "Cannot acquire package lock at ${LockPath}: $($_.Exception.Message)"
    }
    return $LockPath
}

function Remove-EmptyPackageDirectory {
    param([string]$Path)

    try {
        Assert-PlainDirectoryPath $Path
        [IO.Directory]::Delete($Path)
    } catch {
        Write-Warning "Preserved directory ${Path}: $($_.Exception.Message)"
    }
}

function Exit-PackageLock {
    param([string]$Path)

    Assert-PlainDirectoryPath ([IO.Path]::GetDirectoryName($Path))
    $Item = Get-ManagedDestination $Path
    if (-not (Test-PlainFile $Item) -or $Item.Length -ne 0) {
        throw "Package lock changed during the operation: $Path"
    }
    [IO.File]::Delete($Path)
}

function Write-PreservedPaths {
    param([object[]]$Files)

    # Inspect only the package directory and its two known subdirectories.
    # Unexpected paths may themselves be links and are never traversed.
    $Comparer = if ($IsWindows) { [StringComparer]::OrdinalIgnoreCase } else { [StringComparer]::Ordinal }
    foreach ($TargetDir in $Files.TargetDir | Select-Object -Unique) {
        $Known = [Collections.Generic.HashSet[string]]::new($Comparer)
        foreach ($Relative in @('SKILL.md', 'agents', 'assets', 'agents/openai.yaml', 'assets/icon.svg')) {
            [void]$Known.Add([IO.Path]::Combine($TargetDir, $Relative.Replace('/', [IO.Path]::DirectorySeparatorChar)))
        }

        foreach ($Dir in @($TargetDir, [IO.Path]::Combine($TargetDir, 'agents'), [IO.Path]::Combine($TargetDir, 'assets'))) {
            Assert-PlainDirectoryPath $Dir
            if ($null -eq (Get-PathItem $Dir)) { continue }
            foreach ($Entry in Get-ChildItem -LiteralPath $Dir -Force) {
                if (-not $Known.Contains($Entry.FullName)) {
                    Write-Warning "Preserved unmanaged path: $($Entry.FullName)"
                }
            }
        }
    }
}
