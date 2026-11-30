param(
    [string]$Texconv = "F:\fo4dev\tools\TES5Edit-xedit-4.1.5f\Build\Edit Scripts\Texconvx64.exe"
)

$ErrorActionPreference = "Stop"
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$configPath = Join-Path $projectRoot "config\pipeline.json"
$manifestPath = Join-Path $projectRoot "config\source_manifest.json"
$workRoot = Join-Path $projectRoot "work"
$packageRoot = Join-Path $projectRoot "package"
$settings = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json

function ConvertTo-Base64Json {
    param([Parameter(Mandatory = $true)][string]$Json)

    return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Json))
}

if ([int]$settings.schema_version -ne 2) {
    throw "Pipeline config must use schema_version 2"
}
$assets = @($settings.assets)
if ($assets.Count -lt 1) {
    throw "Pipeline config contains no assets"
}

$namespace = [string]$settings.identity.asset_namespace
$meshDirectory = Join-Path $packageRoot "Meshes\$namespace"
$materialDirectory = Join-Path $packageRoot "Materials\$namespace"
$textureDirectory = Join-Path $packageRoot "Textures\$namespace"
foreach ($directory in @($meshDirectory, $materialDirectory, $textureDirectory)) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
}

$collisionSettings = $settings.collision
$invariantCulture = [Globalization.CultureInfo]::InvariantCulture
$collisionOverlap = [Convert]::ToString(
    [double]$collisionSettings.overlap,
    $invariantCulture
)
$havokScale = [Convert]::ToString(
    [double]$collisionSettings.havok_scale,
    $invariantCulture
)
$collisionPrecision = [Convert]::ToString(
    [double]$collisionSettings.precision_game_units,
    $invariantCulture
)
$convexRadius = [Convert]::ToString(
    [double]$collisionSettings.convex_radius_meters,
    $invariantCulture
)
foreach ($asset in $assets) {
    $assetId = [string]$asset.id
    $artifactRole = [string]$asset.artifact_role
    if ($artifactRole -notin @("wearable_armor", "misc_item")) {
        throw "Unsupported artifact_role '$artifactRole' for $assetId"
    }
    $fileStem = [string]$asset.file_stem
    $collisionColumns = [int]$collisionSettings.columns
    $collisionRows = [int]$collisionSettings.rows
    $collisionMaterialHash = [uint64]$collisionSettings.material_hash
    $collisionMassValue = [double]$collisionSettings.mass_kg
    $perHullHoleOverlapFraction = [double](
        $collisionSettings.maximum_per_hull_hole_overlap_fraction
    )
    if ($null -ne $asset.collision) {
        if ($null -ne $asset.collision.columns) {
            $collisionColumns = [int]$asset.collision.columns
        }
        if ($null -ne $asset.collision.rows) {
            $collisionRows = [int]$asset.collision.rows
        }
        if ($null -ne $asset.collision.material_hash) {
            $collisionMaterialHash = [uint64]$asset.collision.material_hash
        }
        if ($null -ne $asset.collision.mass_kg) {
            $collisionMassValue = [double]$asset.collision.mass_kg
        }
        if (
            $null -ne
            $asset.collision.maximum_per_hull_hole_overlap_fraction
        ) {
            $perHullHoleOverlapFraction = [double](
                $asset.collision.maximum_per_hull_hole_overlap_fraction
            )
        }
    }
    $maximumPerHullHoleOverlapFraction = [Convert]::ToString(
        $perHullHoleOverlapFraction,
        $invariantCulture
    )
    $collisionMass = [Convert]::ToString(
        $collisionMassValue,
        $invariantCulture
    )
    $assetWork = Join-Path $workRoot $assetId
    New-Item -ItemType Directory -Force -Path $assetWork | Out-Null

    Write-Output "Preparing $assetId..."
    python (Join-Path $PSScriptRoot "prepare_assets.py") `
        --asset $assetId `
        --config $configPath `
        --manifest $manifestPath `
        --work $workRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Asset preparation failed for $assetId with exit code $LASTEXITCODE"
    }

    $preparationPath = Join-Path $assetWork "prepare_report.json"
    $preparation = Get-Content -LiteralPath $preparationPath -Raw |
        ConvertFrom-Json
    $worldOutput = Join-Path $meshDirectory "${fileStem}_go.nif"
    $materialOutput = Join-Path $materialDirectory "$fileStem.bgsm"

    if ($artifactRole -eq "wearable_armor") {
        $wearableOutput = Join-Path $meshDirectory "$fileStem.nif"
        $wearableImport = @{
            template_path = Join-Path $projectRoot $settings.nif.root_template
            gltf_path = Join-Path $assetWork "wearable.glb"
            output_path = $wearableOutput
            overwrite = $true
        } | ConvertTo-Json -Compress
        $wearableImport = ConvertTo-Base64Json -Json $wearableImport
        python (Join-Path $PSScriptRoot "invoke_nif_mcp.py") `
            nif_import_gltf `
            --arguments-base64 $wearableImport
        if ($LASTEXITCODE -ne 0) {
            throw "Wearable NIF import failed for $assetId with exit code $LASTEXITCODE"
        }
    } else {
        $unexpectedWearable = Join-Path $meshDirectory "$fileStem.nif"
        if (Test-Path -LiteralPath $unexpectedWearable -PathType Leaf) {
            Remove-Item -LiteralPath $unexpectedWearable -Force
        }
    }

    $worldRenderNif = Join-Path $assetWork "world_render.nif"
    $worldImport = @{
        template_path = Join-Path $projectRoot $settings.nif.root_template
        gltf_path = Join-Path $assetWork "world.glb"
        output_path = $worldRenderNif
        overwrite = $true
    } | ConvertTo-Json -Compress
    $worldImport = ConvertTo-Base64Json -Json $worldImport
    python (Join-Path $PSScriptRoot "invoke_nif_mcp.py") `
        nif_import_gltf `
        --arguments-base64 $worldImport
    if ($LASTEXITCODE -ne 0) {
        throw "World NIF import failed for $assetId with exit code $LASTEXITCODE"
    }

    $collisionHulls = Join-Path $assetWork "collision_hulls.json"
    $collisionReport = Join-Path $assetWork "collision_report.json"
    $collisionPreview = Join-Path $assetWork "previews\collision.png"
    python (Join-Path $PSScriptRoot "generate_collision_hulls.py") `
        --input (Join-Path $assetWork "world.glb") `
        --output $collisionHulls `
        --report $collisionReport `
        --preview $collisionPreview `
        --columns $collisionColumns `
        --rows $collisionRows `
        --maximum-points $collisionSettings.maximum_points_per_hull `
        --overlap $collisionOverlap `
        --minimum-triangles $collisionSettings.minimum_triangles_per_cell `
        --silhouette-resolution $collisionSettings.silhouette_resolution `
        --minimum-hole-pixels $collisionSettings.minimum_hole_pixels `
        --maximum-per-hull-hole-overlap-fraction `
            $maximumPerHullHoleOverlapFraction `
        --havok-scale $havokScale `
        --precision-game-units $collisionPrecision `
        --convex-radius-meters $convexRadius `
        --collision-layer $collisionSettings.collision_layer `
        --material-hash $collisionMaterialHash `
        --mass-kg $collisionMass
    if ($LASTEXITCODE -ne 0) {
        throw "Collision point-cloud generation failed for $assetId with exit code $LASTEXITCODE"
    }

    $preElricNif = Join-Path $assetWork "world_pre_elric.nif"
    $collisionArguments = @{
        path = $worldRenderNif
        hulls_path = $collisionHulls
        output_path = $preElricNif
        overwrite = $true
    } | ConvertTo-Json -Compress
    $collisionArguments = ConvertTo-Base64Json -Json $collisionArguments
    python (Join-Path $PSScriptRoot "invoke_nif_mcp.py") `
        nif_add_collision_hulls `
        --arguments-base64 $collisionArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Pre-Elric collision generation failed for $assetId with exit code $LASTEXITCODE"
    }

    $elricArguments = @{
        path = $preElricNif
        output_path = $worldOutput
        overwrite = $true
    } | ConvertTo-Json -Compress
    $elricArguments = ConvertTo-Base64Json -Json $elricArguments
    python (Join-Path $PSScriptRoot "invoke_nif_mcp.py") `
        nif_elric_process `
        --arguments-base64 $elricArguments
    if ($LASTEXITCODE -ne 0) {
        throw "FO4 collision serialization failed for $assetId with exit code $LASTEXITCODE"
    }

    $texturePrefix = "$namespace/$fileStem"
    $materialArguments = @{
        path = Join-Path $projectRoot $settings.material.template
        output_path = $materialOutput
        diffuse = "${texturePrefix}_d.dds"
        normal = "${texturePrefix}_n.dds"
        specular = "${texturePrefix}_s.dds"
        environment_mask = "${texturePrefix}_m.dds"
        specular_strength = [double]$settings.material.specular_strength
        smoothness = [double]$settings.material.smoothness
        two_sided = [bool]$preparation.pbr.doubleSided
        overwrite = $true
    } | ConvertTo-Json -Compress
    $materialArguments = ConvertTo-Base64Json -Json $materialArguments
    python (Join-Path $PSScriptRoot "invoke_nif_mcp.py") `
        material_repath `
        --arguments-base64 $materialArguments
    if ($LASTEXITCODE -ne 0) {
        throw "BGSM creation failed for $assetId with exit code $LASTEXITCODE"
    }

    & (Join-Path $PSScriptRoot "convert_textures.ps1") `
        -AssetId $assetId `
        -Texconv $Texconv `
        -Config $configPath `
        -WorkRoot $workRoot `
        -PackageRoot $packageRoot
}

$pluginArguments = @{
    params = @{
        yaml_dir = Join-Path $projectRoot "plugin_src\military_backapack_spriggit"
        output_path = Join-Path $packageRoot $settings.identity.plugin
    }
} | ConvertTo-Json -Depth 4 -Compress
$pluginArguments = ConvertTo-Base64Json -Json $pluginArguments
python (Join-Path $PSScriptRoot "invoke_fo4_mcp.py") `
    fo4_serialize_plugin `
    --arguments-base64 $pluginArguments
if ($LASTEXITCODE -ne 0) {
    throw "Plugin serialization failed with exit code $LASTEXITCODE"
}

python (Join-Path $PSScriptRoot "validate_package.py") `
    --project-root $projectRoot
if ($LASTEXITCODE -ne 0) {
    throw "Package validation failed with exit code $LASTEXITCODE"
}

Write-Output (
    "Build complete for $($assets.Count) assets. Package remains local at " +
    "$packageRoot; nothing was deployed."
)
