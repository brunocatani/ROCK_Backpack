param(
    [Parameter(Mandatory = $true)]
    [string]$InputGlb,
    [string]$OutputGlb = (Join-Path $PSScriptRoot "..\work\military_backpack_optimized.glb"),
    [string]$Config = (Join-Path $PSScriptRoot "..\config\pipeline.json"),
    [string]$Image = "military-backapack-meshoptimizer:local"
)

$ErrorActionPreference = "Stop"

$source = Get-Item -LiteralPath $InputGlb -ErrorAction Stop
if ($source.Extension -ne ".glb") {
    throw "Optimizer input must be a GLB file: $($source.FullName)"
}

$output = [IO.Path]::GetFullPath($OutputGlb)
$outputDirectory = Split-Path -Parent $output
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null

$settings = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
$ratio = [string]$settings.mesh.target_triangle_ratio
$errorLimit = [string]$settings.mesh.maximum_simplification_error
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))

docker image inspect $Image *> $null
if ($LASTEXITCODE -ne 0) {
    docker build `
        --tag $Image `
        --file (Join-Path $projectRoot "tools\Dockerfile.meshoptimizer") `
        $projectRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Docker failed to build $Image"
    }
}

$inputMount = "$($source.Directory.FullName):/input:ro"
$outputMount = "${outputDirectory}:/output"
$containerOutput = "/output/$([IO.Path]::GetFileName($output))"

docker run --rm `
    --volume $inputMount `
    --volume $outputMount `
    $Image `
    -i "/input/$($source.Name)" `
    -o $containerOutput `
    -si $ratio `
    -se $errorLimit `
    -noq `
    -kn `
    -km `
    -ke
if ($LASTEXITCODE -ne 0) {
    throw "Docker GLB optimization failed with exit code $LASTEXITCODE"
}
if (-not (Test-Path -LiteralPath $output -PathType Leaf)) {
    throw "Optimizer did not create the expected output: $output"
}

Get-Item -LiteralPath $output | Select-Object FullName, Length, LastWriteTime
