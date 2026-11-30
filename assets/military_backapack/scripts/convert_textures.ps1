param(
    [Parameter(Mandatory = $true)]
    [string]$AssetId,
    [string]$Texconv = "F:\fo4dev\tools\TES5Edit-xedit-4.1.5f\Build\Edit Scripts\Texconvx64.exe",
    [string]$Config = (Join-Path $PSScriptRoot "..\config\pipeline.json"),
    [string]$WorkRoot = (Join-Path $PSScriptRoot "..\work"),
    [string]$PackageRoot = (Join-Path $PSScriptRoot "..\package")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Texconv -PathType Leaf)) {
    throw "Texconv was not found: $Texconv"
}
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
    throw "Pipeline config was not found: $Config"
}

$settings = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
$matches = @($settings.assets | Where-Object { $_.id -ceq $AssetId })
if ($matches.Count -ne 1) {
    throw "Asset '$AssetId' must identify exactly one configured asset"
}

$asset = $matches[0]
$fileStem = [string]$asset.file_stem
$namespace = [string]$settings.identity.asset_namespace
$textureSettings = $settings.textures
$sourceDirectory = Join-Path ([IO.Path]::GetFullPath($WorkRoot)) "$AssetId\textures"
$outputDirectory = Join-Path (
    [IO.Path]::GetFullPath($PackageRoot)
) "Textures\$namespace"
$jobs = @(
    @{
        Source = Join-Path $sourceDirectory "${fileStem}_d.png"
        Format = $textureSettings.diffuse_format
        OutputName = "${fileStem}_d.dds"
        Extra = @("-bcquick")
    },
    @{
        Source = Join-Path $sourceDirectory "${fileStem}_n.png"
        Format = $textureSettings.normal_format
        OutputName = "${fileStem}_n.dds"
        Extra = @()
    },
    @{
        Source = Join-Path $sourceDirectory "${fileStem}_s.png"
        Format = $textureSettings.specular_format
        OutputName = "${fileStem}_s.dds"
        Extra = @("-bcquick")
    },
    @{
        Source = Join-Path $sourceDirectory "${fileStem}_m.png"
        Format = $textureSettings.metalness_format
        OutputName = "${fileStem}_m.dds"
        Extra = @()
    }
)

New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$outputRoot = [IO.Path]::GetFullPath($outputDirectory).TrimEnd("\") + "\"

foreach ($job in $jobs) {
    if (-not (Test-Path -LiteralPath $job.Source -PathType Leaf)) {
        throw "Prepared texture was not found: $($job.Source)"
    }

    $arguments = @(
        "-f", $job.Format,
        "-m", "0",
        "-singleproc",
        "-y",
        "-nologo",
        "-o", $outputDirectory
    ) + $job.Extra + @($job.Source)

    & $Texconv @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Texconv failed for $($job.Source) with exit code $LASTEXITCODE"
    }

    $generatedName = [IO.Path]::ChangeExtension(
        [IO.Path]::GetFileName($job.Source),
        ".DDS"
    )
    $generated = Join-Path $outputRoot $generatedName
    $desired = Join-Path $outputRoot $job.OutputName
    $resolvedDesired = [IO.Path]::GetFullPath($desired)
    if (-not $resolvedDesired.StartsWith(
        $outputRoot,
        [StringComparison]::OrdinalIgnoreCase
    )) {
        throw "Refusing to move a converted texture outside $outputRoot"
    }
    if (-not (Test-Path -LiteralPath $generated -PathType Leaf)) {
        throw "Texconv did not create the expected output: $generated"
    }
    if ([IO.Path]::GetFileName($generated) -cne $job.OutputName) {
        $temporaryName = "$($job.OutputName).case-normalization"
        Rename-Item -LiteralPath $generated -NewName $temporaryName
        Rename-Item `
            -LiteralPath (Join-Path $outputRoot $temporaryName) `
            -NewName $job.OutputName
    }
}

Get-ChildItem -LiteralPath $outputDirectory -Filter "${fileStem}_*.dds" |
    Sort-Object Name |
    Select-Object Name, Length
