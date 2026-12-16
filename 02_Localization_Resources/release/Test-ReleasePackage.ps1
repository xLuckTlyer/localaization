param(
    [Parameter(Mandatory = $true)]
    [string] $PackagePath,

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

function Get-ZipPathParts {
    param([Parameter(Mandatory = $true)] [string] $Path)
    return @($Path -replace "\\", "/" -split "/" | Where-Object { $_ })
}

function Test-AllowedRoot {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Path,
        [Parameter(Mandatory = $true)]
        [string[]] $Roots
    )

    $normalized = ($Path -replace "\\", "/").TrimStart("/")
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

if (-not (Test-Path -LiteralPath $PackagePath -PathType Leaf)) {
    throw "Package not found: $PackagePath"
}

$resolvedPackage = (Resolve-Path -LiteralPath $PackagePath).Path
$issues = [System.Collections.Generic.List[object]]::new()
$zip = [System.IO.Compression.ZipFile]::OpenRead($resolvedPackage)

try {
    $entries = @($zip.Entries | Where-Object { -not [string]::IsNullOrWhiteSpace($_.FullName) })
    $fileEntries = @($entries | Where-Object { -not $_.FullName.EndsWith("/") -and -not $_.FullName.EndsWith("\") })

    if ($fileEntries.Count -eq 0) {
        Add-Issue -List $issues -Level "error" -Message "Package contains no files."
    }

    $duplicatePaths = @($fileEntries | Group-Object {
        ($_.FullName -replace "\\", "/").TrimStart("/").ToLowerInvariant()
    } | Where-Object { $_.Count -gt 1 })
    foreach ($duplicate in $duplicatePaths) {
        Add-Issue -List $issues -Level "error" -Message "Duplicate zip entry path is not allowed." -Path $duplicate.Group[0].FullName
    }

    foreach ($doc in $RequiredDocs) {
        $hasDoc = $fileEntries | Where-Object {
            ($_.FullName -replace "\\", "/").Equals($doc, [System.StringComparison]::OrdinalIgnoreCase)
        } | Select-Object -First 1
        if (-not $hasDoc) {
            Add-Issue -List $issues -Level "error" -Message "Required root-level document is missing." -Path $doc
        }
    }

    $topLevelNames = @($fileEntries | ForEach-Object {
        $parts = @(Get-ZipPathParts -Path $_.FullName)
        if ($parts.Count -gt 0) { $parts[0] }
    } | Where-Object { $_ } | Sort-Object -Unique)

    $nonDocFiles = @($fileEntries | Where-Object {
        $name = ($_.FullName -replace "\\", "/")
        -not ($RequiredDocs | Where-Object { $name.Equals($_, [System.StringComparison]::OrdinalIgnoreCase) }) -and
        -not $name.EndsWith(".sha256", [System.StringComparison]::OrdinalIgnoreCase)
    })

    foreach ($entry in $nonDocFiles) {
        if (-not (Test-AllowedRoot -Path $entry.FullName -Roots $AllowedRoots)) {
            Add-Issue -List $issues -Level "error" -Message "Package file is outside the allowed install-relative roots." -Path $entry.FullName
        }
    }

    if ($nonDocFiles.Count -gt 0) {
        $nonDocTopLevels = @($nonDocFiles | ForEach-Object {
            $parts = @(Get-ZipPathParts -Path $_.FullName)
            if ($parts.Count -gt 0) { $parts[0] }
        } | Where-Object { $_ } | Sort-Object -Unique)

        if ($nonDocTopLevels.Count -eq 1 -and -not (Test-AllowedRoot -Path $nonDocTopLevels[0] -Roots $AllowedRoots)) {
            Add-Issue -List $issues -Level "error" -Message "Package appears to contain an outer folder shell. Zip the stage directory contents instead of the stage directory itself." -Path $nonDocTopLevels[0]
        }
    }

    $badPathPatterns = @(
        @{ level = "error"; pattern = '(^|/)\.\.(/|$)'; message = "Path traversal segment is not allowed." },
        @{ level = "error"; pattern = '^[A-Za-z]:'; message = "Absolute Windows path is not allowed inside a zip." },
        @{ level = "warning"; pattern = '(^|/)(cache|saves|save|logs?|traceback|__pycache__)(/|$)'; message = "Cache/save/log path is suspicious for a release patch." },
        @{ level = "warning"; pattern = '(^|/)(paratranz_export|paratranz_exports|artifact_unpacked|manual_downloads|archive|legacy|reference)(/|$)'; message = "Workspace/export/archive path should not be in a release patch." },
        @{ level = "warning"; pattern = '\.(rpyc|rpymc|sav|log|tmp)$'; message = "Generated/cache file extension is suspicious for a release patch." }
    )

    foreach ($entry in $fileEntries) {
        $path = ($entry.FullName -replace "\\", "/")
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

        if (-not $AllowExecutableFiles -and $path -match '\.(exe|dll|so|dylib)$') {
            Add-Issue -List $issues -Level "warning" -Message "Executable/runtime file found. Confirm it is truly required for localization." -Path $entry.FullName
        }

        if (-not $AllowGameArchives -and $path -match '\.(rpa|pck)$') {
            Add-Issue -List $issues -Level "warning" -Message "Large game archive/resource pack found. Confirm the patch cannot be smaller." -Path $entry.FullName
        }
    }

    $packageInfo = Get-Item -LiteralPath $resolvedPackage
    Write-Host "Package: $resolvedPackage"
    Write-Host "Size: $($packageInfo.Length) bytes"
    Write-Host "Files: $($fileEntries.Count)"
    Write-Host "Top-level entries: $($topLevelNames -join ', ')"
    Write-Host "Allowed roots: $($AllowedRoots -join ', ')"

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
}
finally {
    $zip.Dispose()
}
