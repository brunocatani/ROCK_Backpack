from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any

from glb_utils import accessor_array, load_glb
from mcp_client import extract_payload, failure_reason, open_session


NIF_MCP = Path(r"F:\fo4dev\devtools\nif_mcp\server.py")
FO4_MCP = Path(r"F:\fo4dev\devtools\fo4_mcp\server.py")
BODY_SLOT = "0x01000000"
ADDITIONAL_RACES = [
    "0x000EAFB6",
    "0x00013746",
    "0x000E8D09",
]
ARTIFACT_ROLES = {"wearable_armor", "misc_item"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_source_path(project_root: Path, configured_path: str) -> Path:
    path = Path(configured_path)
    if not path.is_absolute():
        path = project_root / path
    return path.resolve()


def dds_info(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    require(len(raw) >= 128, f"DDS is too short: {path}")
    require(raw[:4] == b"DDS ", f"DDS magic is invalid: {path}")
    height, width = struct.unpack_from("<II", raw, 12)
    mip_count = struct.unpack_from("<I", raw, 28)[0]
    four_cc = raw[84:88].decode("ascii", errors="replace")
    if four_cc == "DX10":
        require(len(raw) >= 148, f"DDS DX10 header is truncated: {path}")
        format_name = f"DXGI_{struct.unpack_from('<I', raw, 128)[0]}"
    else:
        format_name = four_cc.rstrip("\x00")
    return {
        "width": width,
        "height": height,
        "mips": mip_count,
        "format": format_name,
    }


def require_tool_success(result: Any, label: str) -> dict[str, Any]:
    raw = result.model_dump(mode="json")
    reason = failure_reason(raw)
    require(reason is None, f"{label} failed: {reason}")
    payload = extract_payload(raw)
    require(isinstance(payload, dict), f"{label} returned no JSON object")
    return payload


def subrecords(record: dict[str, Any], record_type: str) -> list[dict[str, Any]]:
    return [
        item
        for item in record.get("subrecords", [])
        if item.get("type") == record_type
    ]


def one_subrecord(record: dict[str, Any], record_type: str) -> dict[str, Any]:
    matches = subrecords(record, record_type)
    require(
        len(matches) == 1,
        f"{record.get('type')} {record.get('form_id')} must contain exactly "
        f"one {record_type} subrecord",
    )
    return matches[0]


def decode_hex_c_string(value: str, label: str) -> str:
    try:
        raw = bytes.fromhex(value)
    except ValueError as error:
        raise RuntimeError(f"{label} is not valid hexadecimal data") from error
    require(raw.endswith(b"\x00"), f"{label} is not NUL terminated")
    try:
        return raw[:-1].decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(f"{label} is not valid UTF-8 text") from error


def plugin_form_id(local_form_id: str) -> str:
    require(
        len(local_form_id) == 6
        and all(character in "0123456789abcdefABCDEF" for character in local_form_id),
        f"invalid six-digit local FormID: {local_form_id}",
    )
    return f"0x01{local_form_id.upper()}"


def validate_config(config: dict[str, Any], manifest: dict[str, Any]) -> None:
    require(config.get("schema_version") == 2, "pipeline config schema is not 2")
    require(manifest.get("schema_version") == 2, "source manifest schema is not 2")
    assets = config.get("assets")
    require(isinstance(assets, list) and assets, "pipeline contains no assets")
    for key in (
        "id",
        "source",
        "file_stem",
        "display_name",
        "editor_id",
    ):
        values = [asset.get(key) for asset in assets]
        require(all(values), f"one or more assets has no {key}")
        require(len(set(values)) == len(values), f"asset {key} values are not unique")

    configured_form_ids: list[str] = []
    armor_editor_ids: list[str] = []
    sources = manifest.get("sources", {})
    require(isinstance(sources, dict), "source manifest sources must be an object")
    for asset in assets:
        asset_id = asset["id"]
        artifact_role = asset.get("artifact_role")
        require(
            artifact_role in ARTIFACT_ROLES,
            f"{asset_id} has unsupported artifact_role {artifact_role!r}",
        )
        require(
            asset["source"] in sources,
            f"{asset_id} references an unknown source {asset['source']}",
        )
        require(
            isinstance(asset.get("minimum_preserved_holes"), int)
            and asset["minimum_preserved_holes"] >= 0,
            f"{asset_id} has an invalid minimum_preserved_holes",
        )
        weight = asset.get("weight")
        require(
            isinstance(weight, (int, float))
            and math.isfinite(float(weight))
            and float(weight) > 0.0,
            f"{asset_id} has an invalid inventory weight",
        )

        if artifact_role == "wearable_armor":
            for key in (
                "addon_editor_id",
                "arma_form_id",
                "armo_form_id",
                "description",
            ):
                require(asset.get(key), f"{asset_id} has no {key}")
            require(
                "misc_form_id" not in asset and "world_fit" not in asset,
                f"{asset_id} mixes wearable and miscellaneous record contracts",
            )
            armor_editor_ids.append(asset["addon_editor_id"])
            configured_form_ids.extend(
                [asset["arma_form_id"], asset["armo_form_id"]]
            )
        else:
            for key in ("misc_form_id", "value", "world_fit"):
                require(key in asset, f"{asset_id} has no {key}")
            require(
                all(
                    key not in asset
                    for key in (
                        "addon_editor_id",
                        "arma_form_id",
                        "armo_form_id",
                    )
                ),
                f"{asset_id} misc item contains wearable-only record fields",
            )
            require(
                isinstance(asset["value"], int) and asset["value"] >= 0,
                f"{asset_id} has an invalid MISC value",
            )
            configured_form_ids.append(asset["misc_form_id"])

    require(
        len(
            set([asset["editor_id"] for asset in assets] + armor_editor_ids)
        )
        == len(assets) + len(armor_editor_ids),
        "configured plugin editor IDs are not unique",
    )
    require(
        len(set(configured_form_ids)) == len(configured_form_ids),
        "configured plugin FormIDs overlap",
    )
    for form_id in configured_form_ids:
        plugin_form_id(form_id)


def validate_preparation(
    project_root: Path,
    asset: dict[str, Any],
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], int, int]:
    asset_id = asset["id"]
    report_path = project_root / "work" / asset_id / "prepare_report.json"
    require(report_path.is_file(), f"preparation report is missing: {report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    source_entry = manifest["sources"][asset["source"]]
    source = resolve_source_path(project_root, source_entry["path"])
    require(source.is_file(), f"source GLB is missing: {source}")

    require(report["assetId"] == asset_id, f"{asset_id} preparation identity is wrong")
    require(
        report["artifactRole"] == asset["artifact_role"],
        f"{asset_id} preparation used the wrong artifact role",
    )
    require(
        report["sourceKey"] == asset["source"],
        f"{asset_id} preparation used the wrong source key",
    )
    require(
        Path(report["source"]).resolve() == source,
        f"{asset_id} preparation used the wrong source path",
    )
    require(
        report["sourceBytes"] == source_entry["bytes"]
        and report["sourceSha256"] == source_entry["sha256"]
        and source.stat().st_size == source_entry["bytes"]
        and sha256(source) == source_entry["sha256"],
        f"{asset_id} source identity differs from source_manifest.json",
    )
    require(
        report["vertices"] == source_entry["vertices"]
        and report["triangles"] == source_entry["triangles"],
        f"{asset_id} prepared geometry differs from source_manifest.json",
    )
    require(
        0 < report["vertices"] <= 65535,
        f"{asset_id} exceeds the FO4 per-shape vertex limit",
    )
    require(report["triangles"] > 0, f"{asset_id} contains no triangles")

    material_manifest = source_entry.get("material")
    require(
        isinstance(material_manifest, dict),
        f"{asset_id} source manifest lacks a material contract",
    )
    require(
        sorted(report["declaredExtensions"])
        == sorted(material_manifest["declared_extensions"]),
        f"{asset_id} declared glTF extensions changed",
    )
    require(
        report["requiredExtensions"] == [],
        f"{asset_id} unexpectedly requires a glTF extension",
    )
    require(
        sorted(report["materializedExtensions"])
        == sorted(material_manifest["materialized_extensions"])
        == [],
        f"{asset_id} contains unsupported extension payloads",
    )
    require(
        report["pbr"]["alphaMode"] == material_manifest["alpha_mode"],
        f"{asset_id} alpha mode differs from the manifest",
    )
    require(
        report["pbr"]["doubleSided"] is material_manifest["double_sided"],
        f"{asset_id} two-sided state differs from the source",
    )
    require(
        report["pbr"]["packedMetallicRoughnessChannels"]
        == {
            "red": "unused (not referenced as occlusion by source material)",
            "green": "roughness",
            "blue": "metalness",
        },
        f"{asset_id} PBR channel interpretation changed unexpectedly",
    )

    world_glb_path = project_root / "work" / asset_id / "world.glb"
    require(
        world_glb_path.is_file(),
        f"{asset_id} prepared world GLB is missing",
    )
    require(
        Path(report["world"]).resolve() == world_glb_path.resolve(),
        f"{asset_id} world report path is wrong",
    )
    prepared_glb_paths = [("world", world_glb_path)]
    wearable_glb_path = project_root / "work" / asset_id / "wearable.glb"
    if asset["artifact_role"] == "wearable_armor":
        require(
            wearable_glb_path.is_file() and "wearable" in report,
            f"{asset_id} prepared wearable GLB is missing",
        )
        require(
            Path(report["wearable"]).resolve() == wearable_glb_path.resolve(),
            f"{asset_id} wearable report path is wrong",
        )
        prepared_glb_paths.append(("wearable", wearable_glb_path))
    else:
        require(
            "wearable" not in report and not wearable_glb_path.exists(),
            f"{asset_id} misc item unexpectedly produced wearable geometry",
        )

    expected_vertices = report["vertices"]
    expected_triangles = report["triangles"]
    for label, prepared_glb_path in prepared_glb_paths:
        prepared_glb = load_glb(prepared_glb_path)
        meshes = prepared_glb.document.get("meshes", [])
        require(
            len(meshes) == 1,
            f"{asset_id} prepared {label} GLB must contain one mesh",
        )
        primitives = meshes[0].get("primitives", [])
        require(
            len(primitives) == 1,
            f"{asset_id} prepared {label} GLB must contain one primitive",
        )
        primitive = primitives[0]
        actual_vertices = int(
            accessor_array(
                prepared_glb,
                primitive["attributes"]["POSITION"],
            ).shape[0]
        )
        indices = accessor_array(prepared_glb, primitive["indices"]).reshape(-1)
        require(
            indices.size % 3 == 0,
            f"{asset_id} {label} index count is not triangular",
        )
        actual_triangles = int(indices.size // 3)
        require(
            actual_vertices == expected_vertices
            and actual_triangles == expected_triangles,
            f"{asset_id} prepared {label} GLB counts differ from its report",
        )
        require(
            int(indices.max()) < 65535,
            f"{asset_id} prepared {label} GLB has an out-of-range FO4 index",
        )
    return report, expected_vertices, expected_triangles


def validate_collision_report(
    project_root: Path,
    asset: dict[str, Any],
    collision_config: dict[str, Any],
    preparation: dict[str, Any],
) -> dict[str, Any]:
    asset_id = asset["id"]
    path = project_root / "work" / asset_id / "collision_report.json"
    require(path.is_file(), f"collision report is missing: {path}")
    report = json.loads(path.read_text(encoding="utf-8"))
    asset_collision = asset.get("collision", {})
    expected_columns = asset_collision.get(
        "columns",
        collision_config["columns"],
    )
    expected_rows = asset_collision.get("rows", collision_config["rows"])
    expected_overlap_fraction = asset_collision.get(
        "maximum_per_hull_hole_overlap_fraction",
        collision_config["maximum_per_hull_hole_overlap_fraction"],
    )
    require(
        report["grid"]["baseColumns"] == expected_columns
        and report["grid"]["baseRows"] == expected_rows,
        f"{asset_id} collision base grid differs from its configured policy",
    )
    require(
        0 < report["hullCount"] <= collision_config["maximum_hulls"],
        f"{asset_id} collision hull count is outside the configured bound: "
        f"{report['hullCount']}",
    )
    require(
        report["maximumPointsPerHull"]
        == collision_config["maximum_points_per_hull"],
        f"{asset_id} collision point limit differs from the config",
    )
    require(
        report["triangleCoverage"]
        >= collision_config["minimum_triangle_coverage"],
        f"{asset_id} collision triangle coverage is too low: "
        f"{report['triangleCoverage']:.3%}",
    )
    silhouette = report["silhouette"]
    require(
        silhouette["preservedHoleCount"] >= asset["minimum_preserved_holes"],
        f"{asset_id} preserved {silhouette['preservedHoleCount']} openings; "
        f"{asset['minimum_preserved_holes']} are required",
    )
    require(
        math.isclose(
            silhouette["maximumPerHullHoleOverlapFraction"],
            expected_overlap_fraction,
            abs_tol=1.0e-12,
        ),
        f"{asset_id} per-hull opening tolerance differs from the config",
    )
    expected_per_hull_overlap = max(
        2,
        math.ceil(
            silhouette["preservedHolePixels"]
            * expected_overlap_fraction
        ),
    )
    require(
        silhouette["maximumPerHullHoleOverlapPixels"]
        == expected_per_hull_overlap,
        f"{asset_id} area-scaled per-hull opening tolerance is wrong",
    )
    require(
        silhouette["collisionCoveredHolePixels"]
        <= silhouette["maximumAllowedCollisionCoveredHolePixels"],
        f"{asset_id} compound collision closes too much of a preserved opening",
    )
    require(
        all(
            4 <= hull["outputPoints"]
            <= collision_config["maximum_points_per_hull"]
            and hull["holeOverlapPixels"] <= expected_per_hull_overlap
            for hull in report["hulls"]
        ),
        f"{asset_id} contains a collision hull outside its point/opening limits",
    )
    expected_physics = {
        "havokScale": asset_collision.get(
            "havok_scale",
            collision_config["havok_scale"],
        ),
        "precisionGameUnits": asset_collision.get(
            "precision_game_units",
            collision_config["precision_game_units"],
        ),
        "convexRadiusMeters": asset_collision.get(
            "convex_radius_meters",
            collision_config["convex_radius_meters"],
        ),
        "collisionLayer": asset_collision.get(
            "collision_layer",
            collision_config["collision_layer"],
        ),
        "materialHash": asset_collision.get(
            "material_hash",
            collision_config["material_hash"],
        ),
        "massKg": asset_collision.get(
            "mass_kg",
            collision_config["mass_kg"],
        ),
    }
    require(
        report["physics"] == expected_physics,
        f"{asset_id} collision physics differs from the pipeline config",
    )
    collision_bounds = report["collisionPointBoundsGameUnits"]
    for label, expected_key in (
        ("minimum", "world_minimum_game_units"),
        ("maximum", "world_maximum_game_units"),
    ):
        require(
            all(
                math.isclose(actual, expected, abs_tol=0.01)
                for actual, expected in zip(
                    collision_bounds[label],
                    preparation[expected_key],
                    strict=True,
                )
            ),
            f"{asset_id} collision {label} bounds do not align with its world model",
        )
    return report


def validate_dds_set(
    texture_dir: Path,
    file_stem: str,
    texture_config: dict[str, Any],
    preparation: dict[str, Any],
) -> tuple[dict[str, Any], list[Path]]:
    paths = {
        "diffuse": texture_dir / f"{file_stem}_d.dds",
        "normal": texture_dir / f"{file_stem}_n.dds",
        "specular": texture_dir / f"{file_stem}_s.dds",
        "metalness": texture_dir / f"{file_stem}_m.dds",
    }
    for path in paths.values():
        require(path.is_file(), f"required texture is missing: {path}")
    dds = {label: dds_info(path) for label, path in paths.items()}
    require(
        dds["diffuse"]["format"] == "DXGI_98",
        f"{file_stem} diffuse is not BC7_UNORM: {dds['diffuse']}",
    )
    require(
        dds["normal"]["format"] in {"BC5U", "ATI2", "DXGI_83"},
        f"{file_stem} normal is not BC5_UNORM: {dds['normal']}",
    )
    require(
        dds["specular"]["format"] == "DXGI_98",
        f"{file_stem} specular is not BC7_UNORM: {dds['specular']}",
    )
    require(
        dds["metalness"]["format"] in {"ATI1", "BC4U", "DXGI_80"},
        f"{file_stem} metalness is not BC4_UNORM: {dds['metalness']}",
    )
    maximum_dimensions = {
        "diffuse": texture_config["maximum_dimension"],
        "normal": texture_config["maximum_dimension"],
        "specular": texture_config["specular_dimension"],
        "metalness": texture_config["metalness_dimension"],
    }
    expected_dimensions = preparation["pbr"]["outputDimensions"]
    for label, info in dds.items():
        dimensions = expected_dimensions[label]
        require(
            isinstance(dimensions, list)
            and len(dimensions) == 2
            and all(
                isinstance(dimension, int) and dimension > 0
                for dimension in dimensions
            ),
            f"{file_stem} {label} preparation dimensions are malformed",
        )
        width, height = dimensions
        maximum_dimension = maximum_dimensions[label]
        require(
            width <= maximum_dimension and height <= maximum_dimension,
            f"{file_stem} {label} exceeds its configured texture maximum",
        )
        require(
            info["width"] == width and info["height"] == height,
            f"{file_stem} {label} dimensions are wrong: {info}",
        )
        expected_mips = int(math.log2(max(width, height))) + 1
        require(
            info["mips"] == expected_mips,
            f"{file_stem} {label} mip chain is incomplete: {info}",
        )
    return dds, list(paths.values())


async def validate_nifs(
    package: Path,
    assets: list[dict[str, Any]],
    asset_state: dict[str, dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    require(NIF_MCP.is_file(), f"nif_mcp server was not found: {NIF_MCP}")
    namespace = config["identity"]["asset_namespace"]
    output: dict[str, Any] = {}
    async with open_session(NIF_MCP) as session:
        for asset in assets:
            asset_id = asset["id"]
            state = asset_state[asset_id]
            expected_vertices = state["vertices"]
            expected_triangles = state["triangles"]
            file_stem = asset["file_stem"]
            world = (
                package / "Meshes" / namespace / f"{file_stem}_go.nif"
            )
            material = (
                package / "Materials" / namespace / f"{file_stem}.bgsm"
            )
            required_asset_paths = [world, material]
            nif_paths = [("world", world)]
            if asset["artifact_role"] == "wearable_armor":
                wearable = (
                    package / "Meshes" / namespace / f"{file_stem}.nif"
                )
                required_asset_paths.append(wearable)
                nif_paths.insert(0, ("wearable", wearable))
                state["wearable"] = wearable
            else:
                unexpected_wearable = (
                    package / "Meshes" / namespace / f"{file_stem}.nif"
                )
                require(
                    not unexpected_wearable.exists(),
                    f"{asset_id} misc item retained a wearable NIF",
                )
            for path in required_asset_paths:
                require(path.is_file(), f"required package file is missing: {path}")
            state["world"] = world
            state["material"] = material

            nif_result: dict[str, Any] = {}
            expected_material_path = (
                f"Materials\\{namespace}\\{file_stem}.bgsm"
            )
            for label, path in nif_paths:
                validation = require_tool_success(
                    await session.call_tool("nif_validate", {"path": str(path)}),
                    f"{asset_id} {label} nif_validate",
                )
                require(
                    validation.get("ok") is True,
                    f"{asset_id} {label} NIF did not validate",
                )
                check = require_tool_success(
                    await session.call_tool("nif_check", {"path": str(path)}),
                    f"{asset_id} {label} nif_check",
                )
                require(
                    check.get("ok") is True,
                    f"{asset_id} {label} NIF checker failed",
                )
                stats = require_tool_success(
                    await session.call_tool(
                        "nif_geometry_stats",
                        {"path": str(path)},
                    ),
                    f"{asset_id} {label} nif_geometry_stats",
                )["data"]
                require(
                    stats["shapeCount"] == 1,
                    f"{asset_id} {label} NIF must contain one shape",
                )
                require(
                    stats["vertices"] == expected_vertices
                    and stats["triangles"] == expected_triangles,
                    f"{asset_id} {label} NIF geometry differs from the prepared GLB",
                )
                shape = stats["shapes"][0]
                require(
                    shape.get("name") == asset["editor_id"],
                    f"{asset_id} {label} shape name is wrong",
                )
                require(
                    shape.get("hasUV") is True
                    and shape.get("hasNormals") is True
                    and shape.get("hasTangents") is True,
                    f"{asset_id} {label} lacks UVs, normals, or tangent space",
                )
                require(
                    shape.get("isSkinned")
                    is (
                        asset["artifact_role"] == "wearable_armor"
                        and label == "wearable"
                    ),
                    f"{asset_id} {label} skinning state is wrong",
                )
                blocks = require_tool_success(
                    await session.call_tool("nif_blocks", {"path": str(path)}),
                    f"{asset_id} {label} nif_blocks",
                )["data"]
                shader_blocks = [
                    block
                    for block in blocks
                    if block["type"] == "BSLightingShaderProperty"
                ]
                require(
                    len(shader_blocks) == 1
                    and shader_blocks[0].get("name", "").lower()
                    == expected_material_path.lower(),
                    f"{asset_id} {label} NIF references the wrong BGSM",
                )
                nif_result[label] = stats

                if label == "world":
                    block_types = [block["type"] for block in blocks]
                    for required_type in (
                        "bhkNPCollisionObject",
                        "bhkPhysicsSystem",
                    ):
                        require(
                            block_types.count(required_type) == 1,
                            f"{asset_id} world NIF must contain one {required_type}",
                        )
                    for legacy_type in (
                        "bhkCollisionObject",
                        "bhkRigidBody",
                        "bhkListShape",
                        "bhkConvexVerticesShape",
                    ):
                        require(
                            legacy_type not in block_types,
                            f"{asset_id} world NIF retained {legacy_type}",
                        )
                    physics = require_tool_success(
                        await session.call_tool(
                            "nif_binary_info",
                            {"path": str(path)},
                        ),
                        f"{asset_id} world nif_binary_info",
                    )["data"]
                    require(
                        physics["blockType"] == "bhkPhysicsSystem",
                        f"{asset_id} collision is not owned by bhkPhysicsSystem",
                    )
                    require(
                        physics["prefixHex"].startswith("57e0e057"),
                        f"{asset_id} collision lacks the expected Havok magic",
                    )
                    require(
                        asset.get("collision", {}).get(
                            "minimum_physics_payload_bytes",
                            config["collision"][
                                "minimum_physics_payload_bytes"
                            ],
                        )
                        <= physics["size"]
                        <= config["collision"]["maximum_physics_payload_bytes"],
                        f"{asset_id} collision payload size is outside the "
                        f"configured bound: {physics['size']}",
                    )
                    nif_result["collision"] = {
                        "blocks": block_types,
                        "physics": physics,
                    }

            material_data = require_tool_success(
                await session.call_tool("material_info", {"path": str(material)}),
                f"{asset_id} material_info",
            )["data"]
            require(
                material_data["type"] == "BGSM"
                and material_data["version"] == 2,
                f"{asset_id} material is not BGSM version 2",
            )
            require(
                material_data["twoSided"]
                is state["preparation"]["pbr"]["doubleSided"],
                f"{asset_id} material two-sided flag does not preserve the source",
            )
            require(
                material_data["environmentMapping"] is True
                and math.isclose(material_data["environmentMapScale"], 1.0),
                f"{asset_id} material environment mapping is wrong",
            )
            require(
                material_data["specularEnabled"] is True
                and material_data["specularColor"] == [1.0, 1.0, 1.0],
                f"{asset_id} material specular response is wrong",
            )
            require(
                math.isclose(
                    material_data["specularStrength"],
                    config["material"]["specular_strength"],
                )
                and math.isclose(
                    material_data["smoothness"],
                    config["material"]["smoothness"],
                ),
                f"{asset_id} material scalar policy differs from the config",
            )
            texture_prefix = f"{namespace}/{file_stem}"
            require(
                material_data["textures"][:3]
                == [
                    f"{texture_prefix}_d.dds",
                    f"{texture_prefix}_n.dds",
                    f"{texture_prefix}_s.dds",
                ]
                and material_data["textures"][4] == config["material"]["cubemap"]
                and material_data["textures"][5]
                == f"{texture_prefix}_m.dds",
                f"{asset_id} material texture paths do not match the package",
            )
            nif_result["material"] = material_data
            output[asset_id] = nif_result

        scan = require_tool_success(
            await session.call_tool(
                "nif_scan",
                {
                    "directory": str(package),
                    "report_all": True,
                },
            ),
            "package nif_scan",
        )
        require(scan.get("ok") is True, "package NIF scan failed")
    return output


async def validate_plugin(
    plugin: Path,
    assets: list[dict[str, Any]],
    asset_state: dict[str, dict[str, Any]],
    namespace: str,
) -> dict[str, Any]:
    require(FO4_MCP.is_file(), f"fo4_mcp server was not found: {FO4_MCP}")
    armor_assets = [
        asset
        for asset in assets
        if asset["artifact_role"] == "wearable_armor"
    ]
    misc_assets = [
        asset for asset in assets if asset["artifact_role"] == "misc_item"
    ]
    async with open_session(FO4_MCP) as session:
        type_data = require_tool_success(
            await session.call_tool(
                "fo4_list_record_types",
                {"params": {"plugin_path": str(plugin)}},
            ),
            "fo4_list_record_types",
        )
        expected_counts = {}
        if armor_assets:
            expected_counts["ARMO"] = len(armor_assets)
            expected_counts["ARMA"] = len(armor_assets)
        if misc_assets:
            expected_counts["MISC"] = len(misc_assets)
        require(
            type_data["record_type_counts"] == expected_counts,
            f"unexpected plugin records: {type_data['record_type_counts']}",
        )

        records_by_type: dict[str, dict[str, dict[str, Any]]] = {}
        for record_type, expected_count in expected_counts.items():
            data = require_tool_success(
                await session.call_tool(
                    "fo4_read_records",
                    {
                        "params": {
                            "plugin_path": str(plugin),
                            "record_type": record_type,
                            "limit": expected_count + 10,
                        }
                    },
                ),
                f"fo4_read_records {record_type}",
            )
            require(
                data["total_matched"] == expected_count
                and data["returned"] == expected_count,
                f"{record_type} count differs from the configured collection",
            )
            mapped: dict[str, dict[str, Any]] = {}
            for record in data["records"]:
                editor_id = one_subrecord(record, "EDID")["value"]
                require(
                    editor_id not in mapped,
                    f"duplicate {record_type} editor ID {editor_id}",
                )
                mapped[editor_id] = record
            records_by_type[record_type] = mapped

        record_summary: dict[str, Any] = {}
        for asset in armor_assets:
            asset_id = asset["id"]
            armor = records_by_type["ARMO"].get(asset["editor_id"])
            addon = records_by_type["ARMA"].get(asset["addon_editor_id"])
            require(armor is not None, f"{asset_id} ARMO record is missing")
            require(addon is not None, f"{asset_id} ARMA record is missing")
            expected_armor_form = plugin_form_id(asset["armo_form_id"])
            expected_addon_form = plugin_form_id(asset["arma_form_id"])
            require(
                armor["form_id"] == expected_armor_form,
                f"{asset_id} ARMO FormID is wrong: {armor['form_id']}",
            )
            require(
                addon["form_id"] == expected_addon_form,
                f"{asset_id} ARMA FormID is wrong: {addon['form_id']}",
            )
            require(
                one_subrecord(armor, "FULL")["value"] == asset["display_name"],
                f"{asset_id} display name is wrong",
            )
            require(
                one_subrecord(armor, "DESC")["value"] == asset["description"],
                f"{asset_id} description is wrong",
            )
            require(
                one_subrecord(armor, "BOD2")["value"] == BODY_SLOT
                and one_subrecord(addon, "BOD2")["value"] == BODY_SLOT,
                f"{asset_id} body slot differs from the reference contract",
            )
            require(
                one_subrecord(armor, "MODL")["value"] == expected_addon_form,
                f"{asset_id} ARMO does not link to its ARMA",
            )

            file_stem = asset["file_stem"]
            wearable_path = f"{namespace}\\{file_stem}.nif"
            world_path = f"{namespace}\\{file_stem}_go.nif"
            require(
                decode_hex_c_string(
                    one_subrecord(armor, "MOD2")["value"],
                    f"{asset_id} ARMO MOD2",
                )
                == world_path,
                f"{asset_id} ARMO world-model path is wrong",
            )
            require(
                decode_hex_c_string(
                    one_subrecord(addon, "MOD2")["value"],
                    f"{asset_id} ARMA MOD2",
                )
                == wearable_path
                and decode_hex_c_string(
                    one_subrecord(addon, "MOD3")["value"],
                    f"{asset_id} ARMA MOD3",
                )
                == wearable_path,
                f"{asset_id} ARMA male/female wearable paths are wrong",
            )
            require(
                [item["value"] for item in subrecords(addon, "MODL")]
                == ADDITIONAL_RACES,
                f"{asset_id} ARMA additional races differ from the reference",
            )

            encoded_bounds = bytes.fromhex(one_subrecord(armor, "OBND")["value"])
            require(
                len(encoded_bounds) == 12,
                f"{asset_id} ARMO object bounds are malformed",
            )
            actual_bounds = struct.unpack("<6h", encoded_bounds)
            world_shape = asset_state[asset_id]["nif"]["world"]["shapes"][0]
            expected_bounds = tuple(
                math.floor(value) for value in world_shape["minimum"]
            ) + tuple(math.ceil(value) for value in world_shape["maximum"])
            require(
                actual_bounds == expected_bounds,
                f"{asset_id} ARMO object bounds {actual_bounds} do not match "
                f"the world NIF {expected_bounds}",
            )

            data_raw = bytes.fromhex(one_subrecord(armor, "DATA")["value"])
            require(
                len(data_raw) == 12,
                f"{asset_id} ARMO DATA subrecord is malformed",
            )
            weight = struct.unpack_from("<f", data_raw, 4)[0]
            require(
                math.isclose(weight, float(asset["weight"])),
                f"{asset_id} ARMO weight is wrong: {weight}",
            )
            record_summary[asset_id] = {
                "armo": armor["form_id"],
                "arma": addon["form_id"],
                "wearable": wearable_path,
                "world": world_path,
                "object_bounds": actual_bounds,
                "body_slot": BODY_SLOT,
                "weight": weight,
            }

        for asset in misc_assets:
            asset_id = asset["id"]
            misc = records_by_type["MISC"].get(asset["editor_id"])
            require(misc is not None, f"{asset_id} MISC record is missing")
            expected_misc_form = plugin_form_id(asset["misc_form_id"])
            require(
                misc["form_id"] == expected_misc_form,
                f"{asset_id} MISC FormID is wrong: {misc['form_id']}",
            )
            require(
                one_subrecord(misc, "FULL")["value"] == asset["display_name"],
                f"{asset_id} display name is wrong",
            )
            for wearable_only_subrecord in ("BOD2", "MOD2", "MOD3"):
                require(
                    not subrecords(misc, wearable_only_subrecord),
                    f"{asset_id} MISC contains wearable-only "
                    f"{wearable_only_subrecord} data",
                )

            file_stem = asset["file_stem"]
            world_path = f"{namespace}\\{file_stem}_go.nif"
            require(
                decode_hex_c_string(
                    one_subrecord(misc, "MODL")["value"],
                    f"{asset_id} MISC MODL",
                )
                == world_path,
                f"{asset_id} MISC world-model path is wrong",
            )

            encoded_bounds = bytes.fromhex(one_subrecord(misc, "OBND")["value"])
            require(
                len(encoded_bounds) == 12,
                f"{asset_id} MISC object bounds are malformed",
            )
            actual_bounds = struct.unpack("<6h", encoded_bounds)
            world_shape = asset_state[asset_id]["nif"]["world"]["shapes"][0]
            expected_bounds = tuple(
                math.floor(value) for value in world_shape["minimum"]
            ) + tuple(math.ceil(value) for value in world_shape["maximum"])
            require(
                actual_bounds == expected_bounds,
                f"{asset_id} MISC object bounds {actual_bounds} do not match "
                f"the world NIF {expected_bounds}",
            )

            data_raw = bytes.fromhex(one_subrecord(misc, "DATA")["value"])
            require(
                len(data_raw) == 8,
                f"{asset_id} MISC DATA subrecord is malformed",
            )
            value, weight = struct.unpack("<If", data_raw)
            require(
                value == asset["value"],
                f"{asset_id} MISC value is wrong: {value}",
            )
            require(
                math.isclose(weight, float(asset["weight"])),
                f"{asset_id} MISC weight is wrong: {weight}",
            )
            record_summary[asset_id] = {
                "misc": misc["form_id"],
                "world": world_path,
                "object_bounds": actual_bounds,
                "value": value,
                "weight": weight,
            }
        return {
            "record_types": type_data["record_type_counts"],
            "assets": record_summary,
        }


async def validate(project_root: Path) -> dict[str, Any]:
    config = json.loads(
        (project_root / "config" / "pipeline.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(
        (project_root / "config" / "source_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    validate_config(config, manifest)
    assets = config["assets"]
    package = project_root / "package"
    plugin = package / config["identity"]["plugin"]
    require(plugin.is_file(), f"required plugin is missing: {plugin}")
    namespace = config["identity"]["asset_namespace"]
    texture_dir = package / "Textures" / namespace

    asset_state: dict[str, dict[str, Any]] = {}
    required_files: list[Path] = [plugin]
    for asset in assets:
        preparation, vertices, triangles = validate_preparation(
            project_root,
            asset,
            manifest,
        )
        collision = validate_collision_report(
            project_root,
            asset,
            config["collision"],
            preparation,
        )
        dds, texture_paths = validate_dds_set(
            texture_dir,
            asset["file_stem"],
            config["textures"],
            preparation,
        )
        required_files.extend(texture_paths)
        asset_state[asset["id"]] = {
            "vertices": vertices,
            "triangles": triangles,
            "preparation": preparation,
            "collision": collision,
            "dds": dds,
        }

    nif_results = await validate_nifs(
        package,
        assets,
        asset_state,
        config,
    )
    for asset in assets:
        state = asset_state[asset["id"]]
        state["nif"] = nif_results[asset["id"]]
        required_files.extend([state["world"], state["material"]])
        if asset["artifact_role"] == "wearable_armor":
            required_files.append(state["wearable"])

    plugin_result = await validate_plugin(
        plugin,
        assets,
        asset_state,
        namespace,
    )
    return {
        "package": str(package),
        "asset_count": len(assets),
        "assets": {
            asset["id"]: {
                "source": state["preparation"]["source"],
                "vertices": state["vertices"],
                "triangles": state["triangles"],
                "hulls": state["collision"]["hullCount"],
                "triangle_coverage": state["collision"]["triangleCoverage"],
                "preserved_holes": state["collision"]["silhouette"][
                    "preservedHoleCount"
                ],
                "covered_hole_pixels": state["collision"]["silhouette"][
                    "collisionCoveredHolePixels"
                ],
                "maximum_allowed_covered_hole_pixels": state["collision"][
                    "silhouette"
                ]["maximumAllowedCollisionCoveredHolePixels"],
                "collision_payload_bytes": state["nif"]["collision"]["physics"][
                    "size"
                ],
                "dds": state["dds"],
            }
            for asset in assets
            for state in [asset_state[asset["id"]]]
        },
        "plugin": plugin_result,
        "files": {
            str(path.relative_to(package)): {
                "bytes": path.stat().st_size,
                "sha256": sha256(path),
            }
            for path in required_files
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate the local-only Military Backpack collection."
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    options = parser.parse_args()
    result = asyncio.run(validate(options.project_root.resolve()))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
