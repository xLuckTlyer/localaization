param(
    [Parameter(Mandatory = $true)]
    [string] $PackagePath,

    [ValidateSet('Overlay', 'Sidecar', 'DiffInstaller')]
    [string] $PackageMode = 'Overlay',

    [string[]] $AllowedRoots = @("game"),

    [string[]] $RequiredDocs = @("PATCH_INFO.txt"),

    [switch] $AllowExecutableFiles,

    [switch] $AllowGameArchives
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.IO.Compression.FileSystem

function Add-Issue {
    param(
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[object]] $List,
        [Parameter(Mandatory = $true)]
        [string] $Level,
        [Parameter(Mandatory = $true)]
        [string] $Message,
        [string] $Path = ""
    )

    $List.Add([pscustomobject]@{
        level = $Level
        message = $Message
        path = $Path
    })
}

function Get-Prop {
    param(
        [object] $Obj,
        [string] $Name,
        [object] $Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    return $prop.Value
}

function Get-ZipPathParts {
    param([Parameter(Mandatory = $true)] [string] $Path)
    return @($Path -replace "\\", "/" -split "/" | Where-Object { $_ })
}

function Normalize-ZipPath {
    param([Parameter(Mandatory = $true)] [string] $Path)
    return ($Path -replace "\\", "/").TrimStart("/")
}

function Test-AllowedRoot {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Path,
        [Parameter(Mandatory = $true)]
        [string[]] $Roots
    )

    $normalized = Normalize-ZipPath -Path $Path
    foreach ($root in $Roots) {
        $rootNormalized = ($root -replace "\\", "/").Trim("/")
        if ([string]::IsNullOrWhiteSpace($rootNormalized)) {
            continue
        }
        if ($normalized.Equals($rootNormalized, [System.StringComparison]::OrdinalIgnoreCase) -or
            $normalized.StartsWith("$rootNormalized/", [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    return $false
}

function Get-ZipEntryStreamSha256 {
    param([Parameter(Mandatory = $true)] [System.IO.Compression.ZipArchiveEntry] $Entry)

    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = $Entry.Open()
    try {
        $hashBytes = $sha.ComputeHash($stream)
        return ([System.BitConverter]::ToString($hashBytes) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Test-ZipEntryHasUtf8Bom {
    param([Parameter(Mandatory = $true)] [System.IO.Compression.ZipArchiveEntry] $Entry)

    $stream = $Entry.Open()
    try {
        $buf = New-Object byte[] 3
        $readTotal = 0
        while ($readTotal -lt 3) {
            $n = $stream.Read($buf, $readTotal, 3 - $readTotal)
            if ($n -le 0) { break }
            $readTotal += $n
        }
        if ($readTotal -lt 3) { return $false }
        return ($buf[0] -eq 0xEF -and $buf[1] -eq 0xBB -and $buf[2] -eq 0xBF)
    }
    finally {
        $stream.Dispose()
    }
}

function Read-ZipEntryUtf8Text {
    param([Parameter(Mandatory = $true)] [System.IO.Compression.ZipArchiveEntry] $Entry)

    $stream = $Entry.Open()
    try {
        $reader = [System.IO.StreamReader]::new($stream, [System.Text.Encoding]::UTF8, $true)
        try {
            return $reader.ReadToEnd()
        }
        finally {
            $reader.Dispose()
        }
    }
    finally {
        $stream.Dispose()
    }
}

function Find-HardcodedPathLineInEntry {
    param(
        [Parameter(Mandatory = $true)] [System.IO.Compression.ZipArchiveEntry] $Entry,
        [Parameter(Mandatory = $true)] [string] $Pattern
    )

    $stream = $Entry.Open()
    try {
        $reader = [System.IO.StreamReader]::new($stream, [System.Text.Encoding]::UTF8, $true)
        try {
            $lineNo = 0
            while (-not $reader.EndOfStream) {
                $lineNo++
                $line = $reader.ReadLine()
                if ($null -ne $line -and $line -match $Pattern) {
                    return [pscustomobject]@{
                        lineNumber = $lineNo
                        match      = $Matches[0]
                    }
                }
            }
            return $null
        }
        finally {
            $reader.Dispose()
        }
    }
    finally {
        $stream.Dispose()
    }
}

if (-not (Test-Path -LiteralPath $PackagePath -PathType Leaf)) {
    throw "Package not found: $PackagePath"
}

$resolvedPackage = (Resolve-Path -LiteralPath $PackagePath).Path
$hasExplicitAllowedRoots = $PSBoundParameters.ContainsKey('AllowedRoots')
$issues = [System.Collections.Generic.List[object]]::new()
$declaredComponents = [System.Collections.Generic.List[string]]::new()
$declaredComponentSet = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

$zip = [System.IO.Compression.ZipFile]::OpenRead($resolvedPackage)

try {
    $entries = @($zip.Entries | Where-Object { -not [string]::IsNullOrWhiteSpace($_.FullName) })
    $fileEntries = @($entries | Where-Object { -not $_.FullName.EndsWith("/") -and -not $_.FullName.EndsWith("\") })

    if ($fileEntries.Count -eq 0) {
        Add-Issue -List $issues -Level "error" -Message "Package contains no files."
    }

    $duplicatePaths = @($fileEntries | Group-Object {
        (Normalize-ZipPath -Path $_.FullName).ToLowerInvariant()
    } | Where-Object { $_.Count -gt 1 })
    foreach ($duplicate in $duplicatePaths) {
        Add-Issue -List $issues -Level "error" -Message "Duplicate zip entry path is not allowed." -Path $duplicate.Group[0].FullName
    }

    # Build lookup map (first occurrence for deterministic parsing even if duplicate exists)
    $entryByLowerPath = @{}
    foreach ($fe in $fileEntries) {
        $normLower = (Normalize-ZipPath -Path $fe.FullName).ToLowerInvariant()
        if (-not $entryByLowerPath.ContainsKey($normLower)) {
            $entryByLowerPath[$normLower] = $fe
        }
    }

    foreach ($doc in $RequiredDocs) {
        $hasDoc = $fileEntries | Where-Object {
            (Normalize-ZipPath -Path $_.FullName).Equals($doc, [System.StringComparison]::OrdinalIgnoreCase)
        } | Select-Object -First 1
        if (-not $hasDoc) {
            Add-Issue -List $issues -Level "error" -Message "Required root-level document is missing." -Path $doc
        }
    }

    $topLevelNames = @($fileEntries | ForEach-Object {
        $parts = @(Get-ZipPathParts -Path $_.FullName)
        if ($parts.Count -gt 0) { $parts[0] }
    } | Where-Object { $_ } | Sort-Object -Unique)

    $effectiveAllowedRoots = @()
    if ($PackageMode -eq 'Overlay') {
        $effectiveAllowedRoots = @($AllowedRoots)
    }
    elseif ($PackageMode -eq 'Sidecar') {
        $rootsList = [System.Collections.Generic.List[string]]::new()
        $rootsList.Add('tools')
        $rootsList.Add('payload')
        if ($hasExplicitAllowedRoots) {
            foreach ($r in @($AllowedRoots)) {
                if (-not [string]::IsNullOrWhiteSpace($r)) { $rootsList.Add($r) }
            }
        }
        $effectiveAllowedRoots = @($rootsList.ToArray() | Sort-Object -Unique)
    }
    else {
        # DiffInstaller
        $effectiveAllowedRoots = @('tools', 'payload')
    }

    $nonDocFiles = @($fileEntries | Where-Object {
        $name = Normalize-ZipPath -Path $_.FullName
        $isReqDoc = [bool]($RequiredDocs | Where-Object { $name.Equals($_, [System.StringComparison]::OrdinalIgnoreCase) })
        $isSha = $name.EndsWith(".sha256", [System.StringComparison]::OrdinalIgnoreCase)
        $isRootBat = ($PackageMode -ne 'Overlay') -and ($name -notmatch '/') -and $name.EndsWith('.bat', [System.StringComparison]::OrdinalIgnoreCase)
        (-not $isReqDoc) -and (-not $isSha) -and (-not $isRootBat)
    })

    foreach ($entry in $nonDocFiles) {
        if (-not (Test-AllowedRoot -Path $entry.FullName -Roots $effectiveAllowedRoots)) {
            Add-Issue -List $issues -Level "error" -Message "Package file is outside the allowed install-relative roots." -Path $entry.FullName
        }
    }

    if ($nonDocFiles.Count -gt 0) {
        $nonDocTopLevels = @($nonDocFiles | ForEach-Object {
            $parts = @(Get-ZipPathParts -Path $_.FullName)
            if ($parts.Count -gt 0) { $parts[0] }
        } | Where-Object { $_ } | Sort-Object -Unique)

        if ($nonDocTopLevels.Count -eq 1 -and -not (Test-AllowedRoot -Path $nonDocTopLevels[0] -Roots $effectiveAllowedRoots)) {
            Add-Issue -List $issues -Level "error" -Message "Package appears to contain an outer folder shell. Zip the stage directory contents instead of the stage directory itself." -Path $nonDocTopLevels[0]
        }
    }

    # Mode-specific structural and manifest checks for Sidecar / DiffInstaller
    if ($PackageMode -in @('Sidecar', 'DiffInstaller')) {
        $requiredKitFiles = @(
            'tools/patch_manifest.json',
            'tools/install.ps1',
            'tools/uninstall.ps1'
        )
        foreach ($reqKit in $requiredKitFiles) {
            if (-not $entryByLowerPath.ContainsKey($reqKit.ToLowerInvariant())) {
                Add-Issue -List $issues -Level "error" -Message "Required Patch Kit file is missing for $PackageMode mode." -Path $reqKit
            }
        }

        $rootBats = @($fileEntries | Where-Object {
            $norm = Normalize-ZipPath -Path $_.FullName
            ($norm -notmatch '/') -and $norm.EndsWith('.bat', [System.StringComparison]::OrdinalIgnoreCase)
        })
        if ($rootBats.Count -eq 0) {
            Add-Issue -List $issues -Level "error" -Message "At least one root-level .bat launcher is required for $PackageMode mode."
        }

        if ($entryByLowerPath.ContainsKey('tools/patch_manifest.json')) {
            $manifestEntry = $entryByLowerPath['tools/patch_manifest.json']
            $manifestObj = $null
            try {
                $manifestText = Read-ZipEntryUtf8Text -Entry $manifestEntry
                $manifestObj = $manifestText | ConvertFrom-Json
            }
            catch {
                Add-Issue -List $issues -Level "error" -Message "Failed to parse tools/patch_manifest.json: $($_.Exception.Message)" -Path 'tools/patch_manifest.json'
            }

            if ($null -ne $manifestObj) {
                $mSchema = Get-Prop $manifestObj 'schemaVersion' $null
                if ($mSchema -ne 1) {
                    Add-Issue -List $issues -Level "error" -Message "patch_manifest.json schemaVersion must be 1." -Path 'tools/patch_manifest.json'
                }

                $mMode = [string](Get-Prop $manifestObj 'mode' '')
                if ($mMode -ne $PackageMode) {
                    Add-Issue -List $issues -Level "error" -Message "patch_manifest.json mode '$mMode' does not match -PackageMode '$PackageMode'." -Path 'tools/patch_manifest.json'
                }

                foreach ($reqField in @('patchId', 'gameName', 'patchVersion')) {
                    $val = [string](Get-Prop $manifestObj $reqField '')
                    if ([string]::IsNullOrWhiteSpace($val)) {
                        Add-Issue -List $issues -Level "error" -Message "patch_manifest.json is missing required field '$reqField'." -Path 'tools/patch_manifest.json'
                    }
                }

                $mMarkers = @(Get-Prop $manifestObj 'markerFiles' @() | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
                if ($mMarkers.Count -eq 0) {
                    Add-Issue -List $issues -Level "error" -Message "patch_manifest.json must declare at least one markerFiles entry." -Path 'tools/patch_manifest.json'
                }

                $mEntries = @(Get-Prop $manifestObj 'entries' @())
                if ($mEntries.Count -eq 0) {
                    Add-Issue -List $issues -Level "error" -Message "patch_manifest.json must declare at least one entry in entries." -Path 'tools/patch_manifest.json'
                }

                $declaredPayloadSet = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
                $declaredTargetSet = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
                $hasDiffEntry = $false

                foreach ($mEntry in $mEntries) {
                    $kind = [string](Get-Prop $mEntry 'kind' '')
                    $targetRel = [string](Get-Prop $mEntry 'targetRelPath' '')
                    $payloadRel = Normalize-ZipPath -Path ([string](Get-Prop $mEntry 'payloadPath' ''))
                    $targetSha = ([string](Get-Prop $mEntry 'targetSha256' '')).Trim()
                    $origSha = ([string](Get-Prop $mEntry 'origSha256' '')).Trim()
                    $payloadShaRaw = Get-Prop $mEntry 'payloadSha256' $null
                    $payloadSha = if ($null -ne $payloadShaRaw) { ([string]$payloadShaRaw).Trim().ToLowerInvariant() } else { '' }

                    if ($kind -notin @('diff', 'copy', 'add')) {
                        Add-Issue -List $issues -Level "error" -Message "Invalid manifest entry kind '$kind'." -Path $targetRel
                        continue
                    }

                    if ($PackageMode -eq 'Sidecar' -and $kind -eq 'diff') {
                        Add-Issue -List $issues -Level "error" -Message "Diff entries are not allowed in Sidecar mode." -Path $targetRel
                    }

                    if ([string]::IsNullOrWhiteSpace($targetRel) -or $targetRel -match '(^|[\\/])\.\.([\\/]|$)' -or $targetRel -match '^[A-Za-z]:') {
                        Add-Issue -List $issues -Level "error" -Message "Invalid targetRelPath in patch_manifest.json." -Path $targetRel
                    }
                    else {
                        $normTargetRel = ($targetRel -replace '\\', '/').Trim()
                        while ($normTargetRel.StartsWith('./')) { $normTargetRel = $normTargetRel.Substring(2) }
                        $normTargetRel = $normTargetRel.TrimStart('/')
                        if (-not $declaredTargetSet.Add($normTargetRel)) {
                            Add-Issue -List $issues -Level "error" -Message "Duplicate targetRelPath in tools/patch_manifest.json is not allowed." -Path $targetRel
                        }
                    }

                    if ([string]::IsNullOrWhiteSpace($payloadRel) -or $payloadRel -match '(^|/)\.\.(/|$)' -or $payloadRel -match '^[A-Za-z]:' -or -not $payloadRel.StartsWith('payload/', [System.StringComparison]::OrdinalIgnoreCase)) {
                        Add-Issue -List $issues -Level "error" -Message "Manifest payloadPath must be a safe relative path under payload/." -Path $payloadRel
                    }
                    else {
                        $declaredPayloadSet.Add($payloadRel) | Out-Null
                        $payloadKey = $payloadRel.ToLowerInvariant()
                        if (-not $entryByLowerPath.ContainsKey($payloadKey)) {
                            Add-Issue -List $issues -Level "error" -Message "Manifest payloadPath is missing from the zip package." -Path $payloadRel
                        }
                        else {
                            if ($payloadRel -match '\.(exe|dll|so|dylib|rpa|pck)$') {
                                if ($declaredComponentSet.Add($payloadRel)) {
                                    $declaredComponents.Add($payloadRel)
                                }
                            }
                            if (-not [string]::IsNullOrWhiteSpace($payloadSha)) {
                                if ($payloadSha -notmatch '^[a-f0-9]{64}$') {
                                    Add-Issue -List $issues -Level "error" -Message "Manifest entry has invalid payloadSha256." -Path $payloadRel
                                }
                                else {
                                    $actualPayloadSha = Get-ZipEntryStreamSha256 -Entry $entryByLowerPath[$payloadKey]
                                    if ($actualPayloadSha -ne $payloadSha) {
                                        Add-Issue -List $issues -Level "error" -Message "Payload SHA-256 mismatch against tools/patch_manifest.json (expected $payloadSha, actual $actualPayloadSha)." -Path $payloadRel
                                    }
                                }
                            }
                        }
                    }

                    if ($targetSha -notmatch '^[A-Fa-f0-9]{64}$') {
                        Add-Issue -List $issues -Level "error" -Message "Manifest entry has missing or invalid targetSha256." -Path $targetRel
                    }

                    if ($kind -eq 'diff') {
                        $hasDiffEntry = $true
                        if ($origSha -notmatch '^[A-Fa-f0-9]{64}$') {
                            Add-Issue -List $issues -Level "error" -Message "Diff entry has missing or invalid origSha256." -Path $targetRel
                        }
                    }
                }

                # Reverse check: every zip file under payload/ must be declared in patch_manifest.json
                foreach ($fe in $fileEntries) {
                    $norm = Normalize-ZipPath -Path $fe.FullName
                    if ($norm.StartsWith('payload/', [System.StringComparison]::OrdinalIgnoreCase)) {
                        if (-not $declaredPayloadSet.Contains($norm)) {
                            Add-Issue -List $issues -Level "error" -Message "Undeclared orphan file under payload/ is not registered in tools/patch_manifest.json." -Path $fe.FullName
                        }
                    }
                }

                # Diff tool presence check
                if ($hasDiffEntry) {
                    $diffToolRel = Normalize-ZipPath -Path ([string](Get-Prop $manifestObj 'diffTool' ''))
                    if ([string]::IsNullOrWhiteSpace($diffToolRel) -or $diffToolRel -match '(^|/)\.\.(/|$)' -or $diffToolRel -match '^[A-Za-z]:') {
                        Add-Issue -List $issues -Level "error" -Message "Diff entries exist in patch_manifest.json, but diffTool is missing or invalid." -Path 'tools/patch_manifest.json'
                    }
                    else {
                        $diffToolZipPath = "tools/$diffToolRel"
                        if (-not $entryByLowerPath.ContainsKey($diffToolZipPath.ToLowerInvariant())) {
                            Add-Issue -List $issues -Level "error" -Message "Required diff tool declared in patch_manifest.json is missing from package." -Path $diffToolZipPath
                        }
                        else {
                            if ($declaredComponentSet.Add($diffToolZipPath)) {
                                $declaredComponents.Add($diffToolZipPath)
                            }
                        }
                    }
                }
            }
        }
    }

    $badPathPatterns = @(
        @{ level = "error"; pattern = '(^|/)\.\.(/|$)'; message = "Path traversal segment is not allowed." },
        @{ level = "error"; pattern = '^[A-Za-z]:'; message = "Absolute Windows path is not allowed inside a zip." },
        @{ level = "warning"; pattern = '(^|/)(cache|saves|save|logs?|traceback|__pycache__)(/|$)'; message = "Cache/save/log path is suspicious for a release patch." },
        @{ level = "warning"; pattern = '(^|/)(paratranz_export|paratranz_exports|artifact_unpacked|manual_downloads|archive|legacy|reference)(/|$)'; message = "Workspace/export/archive path should not be in a release patch." },
        @{ level = "warning"; pattern = '\.(rpyc|rpymc|sav|log|tmp)$'; message = "Generated/cache file extension is suspicious for a release patch." }
    )

    $strictHardcodedPathPattern = '(?i)([A-Z]:[\\/]+(Users[\\/]+[^\\/\s"''`]+|SteamLibrary|Program Files|Workspace|Projects)|[\\/]home[\\/]+[^\\/\s"''`]+)'
    $docLocalLeakPattern = '(?i)([A-Z]:[\\/]+(Users[\\/]+[^\\/\s"''`]+|Workspace|Projects)|[\\/]home[\\/]+[^\\/\s"''`]+)'
    $docGenericPathPattern = '(?i)[A-Z]:[\\/]+(SteamLibrary|Program Files)'

    foreach ($entry in $fileEntries) {
        $path = Normalize-ZipPath -Path $entry.FullName
        foreach ($rule in $badPathPatterns) {
            if ($path -match $rule.pattern) {
                Add-Issue -List $issues -Level $rule.level -Message $rule.message -Path $entry.FullName
            }
        }

        $parts = @(Get-ZipPathParts -Path $entry.FullName)
        for ($i = 0; $i -lt ($parts.Count - 1); $i += 1) {
            if ($parts[$i].Equals($parts[$i + 1], [System.StringComparison]::OrdinalIgnoreCase)) {
                Add-Issue -List $issues -Level "warning" -Message "Adjacent duplicate path segment may indicate a doubled game folder." -Path $entry.FullName
                break
            }
        }

        # Global gate 1: Every .ps1 inside the zip MUST start with UTF-8 BOM (EF BB BF)
        if ($path.EndsWith('.ps1', [System.StringComparison]::OrdinalIgnoreCase)) {
            if (-not (Test-ZipEntryHasUtf8Bom -Entry $entry)) {
                Add-Issue -List $issues -Level "error" -Message "PowerShell script (.ps1) must start with UTF-8 BOM (EF BB BF) for Windows PowerShell 5.1 compatibility." -Path $entry.FullName
            }
        }

        # Global gate 2: Scan scripts/manifests/text for hardcoded local absolute paths
        if ($path -match '\.(ps1|bat|cmd|json)$') {
            $hit = Find-HardcodedPathLineInEntry -Entry $entry -Pattern $strictHardcodedPathPattern
            if ($null -ne $hit) {
                Add-Issue -List $issues -Level "error" -Message "Hardcoded local/machine absolute path detected at line $($hit.lineNumber): '$($hit.match)'." -Path $entry.FullName
            }
        }
        elseif ($path -match '\.(txt|md|cfg)$') {
            $leakHit = Find-HardcodedPathLineInEntry -Entry $entry -Pattern $docLocalLeakPattern
            if ($null -ne $leakHit) {
                Add-Issue -List $issues -Level "error" -Message "Hardcoded local workspace/user path detected at line $($leakHit.lineNumber): '$($leakHit.match)'." -Path $entry.FullName
            }
            else {
                $docHit = Find-HardcodedPathLineInEntry -Entry $entry -Pattern $docGenericPathPattern
                if ($null -ne $docHit) {
                    Add-Issue -List $issues -Level "warning" -Message "Absolute Windows path example detected in text/doc at line $($docHit.lineNumber): '$($docHit.match)'." -Path $entry.FullName
                }
            }
        }

        $isDeclaredComponent = $declaredComponentSet.Contains($path)

        if (-not $AllowExecutableFiles -and -not $isDeclaredComponent -and $path -match '\.(exe|dll|so|dylib)$') {
            Add-Issue -List $issues -Level "warning" -Message "Executable/runtime file found. Confirm it is truly required for localization." -Path $entry.FullName
        }

        if (-not $AllowGameArchives -and -not $isDeclaredComponent -and $path -match '\.(rpa|pck)$') {
            Add-Issue -List $issues -Level "warning" -Message "Large game archive/resource pack found. Confirm the patch cannot be smaller." -Path $entry.FullName
        }
    }

    $packageInfo = Get-Item -LiteralPath $resolvedPackage
    Write-Host "Package: $resolvedPackage"
    Write-Host "PackageMode: $PackageMode"
    Write-Host "Size: $($packageInfo.Length) bytes"
    Write-Host "Files: $($fileEntries.Count)"
    Write-Host "Top-level entries: $($topLevelNames -join ', ')"
    Write-Host "Allowed roots: $($effectiveAllowedRoots -join ', ')"
    if ($declaredComponents.Count -gt 0) {
        Write-Host "Declared bundled components (manifest audit): $($declaredComponents -join ', ')"
    }

    if ($issues.Count -gt 0) {
        Write-Host ""
        Write-Host "Issues:"
        $issues | Sort-Object level, path, message | Format-Table -AutoSize
    }
    else {
        Write-Host ""
        Write-Host "No release package issues detected."
    }

    $errorCount = @($issues | Where-Object { $_.level -eq "error" }).Count
    if ($errorCount -gt 0) {
        exit 1
    }
    exit 0
}
finally {
    $zip.Dispose()
}
