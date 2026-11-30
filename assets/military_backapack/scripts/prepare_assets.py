from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from glb_utils import GlbBuilder, accessor_array, embedded_image_bytes, load_glb, save_glb


GAME_UNITS_PER_METER = 64.0 / 0.9144
ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963
Y_UP_ROTATION = [
    -math.sqrt(0.5),
    0.0,
    0.0,
    math.sqrt(0.5),
]


def file_sha256(path: Path) -> str:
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


def materialized_extensions(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        extensions = value.get("extensions")
        if isinstance(extensions, dict):
            found.update(str(name) for name in extensions)
        for child in value.values():
            found.update(materialized_extensions(child))
    elif isinstance(value, list):
        for child in value:
            found.update(materialized_extensions(child))
    return found


def normalized(values: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(values, axis=1, keepdims=True)
    if np.any(lengths <= 1.0e-12):
        raise ValueError("normal array contains a zero-length vector")
    return values / lengths


def matrix_to_quaternion(matrix: np.ndarray) -> list[float]:
    trace = float(np.trace(matrix))
    if trace > 0.0:
        root = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * root
        x = (matrix[2, 1] - matrix[1, 2]) / root
        y = (matrix[0, 2] - matrix[2, 0]) / root
        z = (matrix[1, 0] - matrix[0, 1]) / root
    else:
        diagonal = np.diag(matrix)
        axis = int(np.argmax(diagonal))
        if axis == 0:
            root = math.sqrt(1.0 + matrix[0, 0] - matrix[1, 1] - matrix[2, 2]) * 2.0
            w = (matrix[2, 1] - matrix[1, 2]) / root
            x = 0.25 * root
            y = (matrix[0, 1] + matrix[1, 0]) / root
            z = (matrix[0, 2] + matrix[2, 0]) / root
        elif axis == 1:
            root = math.sqrt(1.0 + matrix[1, 1] - matrix[0, 0] - matrix[2, 2]) * 2.0
            w = (matrix[0, 2] - matrix[2, 0]) / root
            x = (matrix[0, 1] + matrix[1, 0]) / root
            y = 0.25 * root
            z = (matrix[1, 2] + matrix[2, 1]) / root
        else:
            root = math.sqrt(1.0 + matrix[2, 2] - matrix[0, 0] - matrix[1, 1]) * 2.0
            w = (matrix[1, 0] - matrix[0, 1]) / root
            x = (matrix[0, 2] + matrix[2, 0]) / root
            y = (matrix[1, 2] + matrix[2, 1]) / root
            z = 0.25 * root
    quaternion = np.asarray([x, y, z, w], dtype=np.float64)
    quaternion /= np.linalg.norm(quaternion)
    return quaternion.astype(float).tolist()


def nif_rotation_to_gltf(rotation: np.ndarray) -> np.ndarray:
    y_up = np.asarray(
        [
            [1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, -1.0, 0.0],
        ],
        dtype=np.float64,
    )
    return rotation @ y_up


def nif_translation_to_gltf(translation_game_units: np.ndarray) -> list[float]:
    x, y, z = translation_game_units / GAME_UNITS_PER_METER
    return [float(x), float(z), float(-y)]


def source_arrays(source_path: Path) -> tuple[Any, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    glb = load_glb(source_path)
    if len(glb.document.get("meshes", [])) != 1:
        raise ValueError("pipeline currently requires exactly one mesh")
    primitives = glb.document["meshes"][0].get("primitives", [])
    if len(primitives) != 1:
        raise ValueError("pipeline currently requires exactly one primitive")

    primitive = primitives[0]
    attributes = primitive.get("attributes", {})
    required = {"POSITION", "NORMAL", "TEXCOORD_0"}
    missing = sorted(required - set(attributes))
    if missing:
        raise ValueError(f"source primitive is missing attributes: {missing}")
    if "indices" not in primitive:
        raise ValueError("source primitive must be indexed")

    positions = accessor_array(glb, attributes["POSITION"]).astype(np.float64)
    normals = accessor_array(glb, attributes["NORMAL"]).astype(np.float64)
    uvs = accessor_array(glb, attributes["TEXCOORD_0"]).astype(np.float32)
    indices = accessor_array(glb, primitive["indices"]).reshape(-1)
    if positions.shape[0] > 65535:
        raise ValueError(
            f"{positions.shape[0]} vertices exceed the FO4 per-shape limit of 65535"
        )
    if int(indices.max()) >= 65535:
        raise ValueError("an index exceeds the FO4 16-bit index range")
    if indices.size % 3:
        raise ValueError("index count is not divisible by three")

    return glb, positions, normals, uvs, indices.astype(np.uint16)


def fit_wearable(
    positions: np.ndarray,
    normals: np.ndarray,
    fit: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    if fit.get("preserve_proportions") is not True:
        raise ValueError("pipeline requires proportion-preserving uniform scale")

    minimum = positions.min(axis=0)
    maximum = positions.max(axis=0)
    centered = positions - (minimum + maximum) * 0.5

    source_dimensions_nif_order = np.asarray(
        [
            maximum[0] - minimum[0],
            maximum[2] - minimum[2],
            maximum[1] - minimum[1],
        ],
        dtype=np.float64,
    )
    uniform_scale = float(fit["height_game_units"]) / (
        source_dimensions_nif_order[2] * GAME_UNITS_PER_METER
    )

    transform = np.asarray(
        [
            [uniform_scale, 0.0, 0.0],
            [0.0, 0.0, -uniform_scale],
            [0.0, uniform_scale, 0.0],
        ],
        dtype=np.float64,
    )
    fitted_positions = centered @ transform.T
    fitted_dimensions_game_units = (
        source_dimensions_nif_order * GAME_UNITS_PER_METER * uniform_scale
    )
    target_center_game_units = np.asarray(
        [
            float(fit["center_x_game_units"]),
            float(fit["body_side_y_game_units"])
            - fitted_dimensions_game_units[1] * 0.5,
            float(fit["center_z_game_units"]),
        ],
        dtype=np.float64,
    )
    fitted_positions += target_center_game_units / GAME_UNITS_PER_METER

    normal_transform = np.linalg.inv(transform).T
    fitted_normals = normalized(normals @ normal_transform.T)
    return fitted_positions.astype(np.float32), fitted_normals.astype(np.float32)


def fit_world_object(
    positions: np.ndarray,
    normals: np.ndarray,
    fit: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    if fit.get("preserve_proportions") is not True:
        raise ValueError("world-object fitting requires proportion-preserving scale")

    rotation = np.asarray(fit["source_to_nif_rotation"], dtype=np.float64)
    if rotation.shape != (3, 3) or not np.all(np.isfinite(rotation)):
        raise ValueError("source_to_nif_rotation must be a finite 3x3 matrix")
    if not np.allclose(rotation @ rotation.T, np.eye(3), atol=1.0e-6):
        raise ValueError("source_to_nif_rotation must be orthonormal")
    if not math.isclose(float(np.linalg.det(rotation)), 1.0, abs_tol=1.0e-6):
        raise ValueError(
            "source_to_nif_rotation must preserve handedness; reflected geometry "
            "needs an explicit winding policy"
        )

    rotated_positions = positions @ rotation.T
    rotated_normals = normalized(normals @ rotation.T)
    minimum = rotated_positions.min(axis=0)
    maximum = rotated_positions.max(axis=0)
    dimensions = maximum - minimum

    target_dimension = fit["target_dimension"]
    axis_name = str(target_dimension["axis"]).lower()
    axis_by_name = {"x": 0, "y": 1, "z": 2}
    if axis_name not in axis_by_name:
        raise ValueError("world target_dimension axis must be x, y, or z")
    target_game_units = float(target_dimension["game_units"])
    if not math.isfinite(target_game_units) or target_game_units <= 0.0:
        raise ValueError("world target dimension must be positive and finite")
    axis = axis_by_name[axis_name]
    if dimensions[axis] <= 1.0e-12:
        raise ValueError(f"source has no extent on target axis {axis_name}")

    uniform_scale = target_game_units / (
        dimensions[axis] * GAME_UNITS_PER_METER
    )
    fitted_positions = rotated_positions * uniform_scale
    fitted_minimum_game_units = (
        fitted_positions.min(axis=0) * GAME_UNITS_PER_METER
    )
    fitted_maximum_game_units = (
        fitted_positions.max(axis=0) * GAME_UNITS_PER_METER
    )
    translation_game_units = np.asarray(
        [
            float(fit["center_x_game_units"])
            - (
                fitted_minimum_game_units[0]
                + fitted_maximum_game_units[0]
            )
            * 0.5,
            float(fit["center_y_game_units"])
            - (
                fitted_minimum_game_units[1]
                + fitted_maximum_game_units[1]
            )
            * 0.5,
            float(fit["ground_z_game_units"])
            - fitted_minimum_game_units[2],
        ],
        dtype=np.float64,
    )
    if not np.all(np.isfinite(translation_game_units)):
        raise ValueError("world placement targets must be finite")
    fitted_positions += translation_game_units / GAME_UNITS_PER_METER
    return (
        fitted_positions.astype(np.float32),
        rotated_normals.astype(np.float32),
    )


def build_glb(
    *,
    positions: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    indices: np.ndarray,
    material_path: str,
    wearable: bool,
    mesh_name: str,
    bone_name: str,
    bone_transform: dict[str, Any],
) -> Any:
    builder = GlbBuilder()
    position_accessor = builder.add_accessor(
        positions,
        "VEC3",
        5126,
        target=ARRAY_BUFFER,
        include_bounds=True,
    )
    normal_accessor = builder.add_accessor(
        normals,
        "VEC3",
        5126,
        target=ARRAY_BUFFER,
    )
    uv_accessor = builder.add_accessor(
        uvs,
        "VEC2",
        5126,
        target=ARRAY_BUFFER,
    )
    index_accessor = builder.add_accessor(
        indices,
        "SCALAR",
        5123,
        target=ELEMENT_ARRAY_BUFFER,
    )

    attributes = {
        "POSITION": position_accessor,
        "NORMAL": normal_accessor,
        "TEXCOORD_0": uv_accessor,
    }
    mesh_node: dict[str, Any] = {
        "name": mesh_name,
        "mesh": 0,
        "rotation": Y_UP_ROTATION,
        "extras": {"Material Path": material_path},
    }
    scene_nodes = [0]

    if wearable:
        vertex_count = positions.shape[0]
        joints = np.zeros((vertex_count, 4), dtype=np.uint8)
        weights = np.zeros((vertex_count, 4), dtype=np.uint8)
        weights[:, 0] = 255
        joint_accessor = builder.add_accessor(
            joints,
            "VEC4",
            5121,
            target=ARRAY_BUFFER,
        )
        weight_accessor = builder.add_accessor(
            weights,
            "VEC4",
            5121,
            target=ARRAY_BUFFER,
            normalized=True,
        )
        attributes["JOINTS_0"] = joint_accessor
        attributes["WEIGHTS_0"] = weight_accessor

        bone_rotation = np.asarray(bone_transform["rotation"], dtype=np.float64)
        bone_translation = np.asarray(
            bone_transform["translation_game_units"], dtype=np.float64
        )
        bone_scale = float(bone_transform.get("scale", 1.0))

        bone_matrix = np.eye(4, dtype=np.float64)
        bone_matrix[:3, :3] = bone_rotation * bone_scale
        bone_matrix[:3, 3] = bone_translation / GAME_UNITS_PER_METER
        inverse_bind = np.linalg.inv(bone_matrix).astype(np.float32)
        inverse_bind_accessor = builder.add_accessor(
            inverse_bind.T.reshape(1, 16),
            "MAT4",
            5126,
        )

        gltf_bone_rotation = nif_rotation_to_gltf(bone_rotation)
        bone_node = {
            "name": bone_name,
            "translation": nif_translation_to_gltf(bone_translation),
            "rotation": matrix_to_quaternion(gltf_bone_rotation),
            "scale": [bone_scale, bone_scale, bone_scale],
        }
        mesh_node["skin"] = 0
        builder.document["skins"] = [
            {
                "name": f"{mesh_name}Skin",
                "joints": [1],
                "skeleton": 1,
                "inverseBindMatrices": inverse_bind_accessor,
            }
        ]
        builder.document["nodes"] = [mesh_node, bone_node]
        scene_nodes.append(1)
    else:
        builder.document["nodes"] = [mesh_node]

    builder.document["meshes"] = [
        {
            "name": mesh_name,
            "primitives": [
                {
                    "attributes": attributes,
                    "indices": index_accessor,
                    "mode": 4,
                }
            ],
        }
    ]
    builder.document["scenes"] = [{"name": "Scene", "nodes": scene_nodes}]
    builder.document["scene"] = 0
    return builder.finish()


def extract_textures(
    glb: Any,
    output_dir: Path,
    file_stem: str,
    maximum_dimension: int,
    specular_dimension: int,
    metalness_dimension: int,
) -> tuple[dict[str, Path], dict[str, Any]]:
    primitive = glb.document["meshes"][0]["primitives"][0]
    material_index = primitive.get("material")
    if material_index is None:
        raise ValueError("source primitive must select a material")
    materials = glb.document.get("materials", [])
    if not 0 <= material_index < len(materials):
        raise ValueError(f"source material index is invalid: {material_index}")
    material = materials[material_index]

    pbr = material.get("pbrMetallicRoughness", {})
    base_texture = pbr.get("baseColorTexture", {}).get("index")
    metallic_roughness_texture = pbr.get("metallicRoughnessTexture", {}).get("index")
    normal_texture = material.get("normalTexture", {}).get("index")
    if (
        base_texture is None
        or normal_texture is None
        or metallic_roughness_texture is None
    ):
        raise ValueError(
            "source material must contain base-color, normal, and "
            "metallic-roughness textures"
        )
    alpha_mode = material.get("alphaMode", "OPAQUE")
    if alpha_mode != "OPAQUE":
        raise ValueError(
            f"source alpha mode {alpha_mode!r} is not supported by this opaque BGSM"
        )
    if material.get("occlusionTexture", {}).get("index") is not None:
        raise ValueError(
            "source uses an occlusion texture; this BGSM pipeline must define an "
            "explicit AO conversion before it can preserve that input"
        )

    textures = glb.document.get("textures", [])
    for label, texture_index in (
        ("base-color", base_texture),
        ("normal", normal_texture),
        ("metallic-roughness", metallic_roughness_texture),
    ):
        if not 0 <= texture_index < len(textures):
            raise ValueError(f"{label} texture index is invalid: {texture_index}")
        if "source" not in textures[texture_index]:
            raise ValueError(f"{label} texture has no image source")
    base_image = textures[base_texture]["source"]
    normal_image = textures[normal_texture]["source"]
    metallic_roughness_image = textures[metallic_roughness_texture]["source"]
    images = glb.document.get("images", [])
    for label, image_index in (
        ("base-color", base_image),
        ("normal", normal_image),
        ("metallic-roughness", metallic_roughness_image),
    ):
        if not 0 <= image_index < len(images):
            raise ValueError(f"{label} image index is invalid: {image_index}")

    output_dir.mkdir(parents=True, exist_ok=True)

    diffuse = Image.open(io.BytesIO(embedded_image_bytes(glb, base_image))).convert(
        "RGB"
    )
    if max(diffuse.size) > maximum_dimension:
        diffuse.thumbnail(
            (maximum_dimension, maximum_dimension),
            Image.Resampling.LANCZOS,
        )
    base_color_factor = np.asarray(
        pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])[:3],
        dtype=np.float32,
    )
    if base_color_factor.shape != (3,) or np.any(base_color_factor < 0.0):
        raise ValueError("source baseColorFactor is invalid")
    diffuse_array = np.asarray(diffuse, dtype=np.uint8)
    linear_lut = np.where(
        np.linspace(0.0, 1.0, 256, dtype=np.float32) <= 0.04045,
        np.linspace(0.0, 1.0, 256, dtype=np.float32) / 12.92,
        ((np.linspace(0.0, 1.0, 256, dtype=np.float32) + 0.055) / 1.055)
        ** 2.4,
    ).astype(np.float32)
    if not np.allclose(base_color_factor, 1.0):
        factored = np.empty_like(diffuse_array)
        for channel in range(3):
            linear = np.clip(
                linear_lut[diffuse_array[:, :, channel]] * base_color_factor[channel],
                0.0,
                1.0,
            )
            encoded = np.where(
                linear <= 0.0031308,
                linear * 12.92,
                1.055 * np.power(linear, 1.0 / 2.4) - 0.055,
            )
            factored[:, :, channel] = np.rint(encoded * 255.0).astype(np.uint8)
        diffuse_array = factored
        diffuse = Image.fromarray(diffuse_array, "RGB")
    diffuse_path = output_dir / f"{file_stem}_d.png"
    diffuse.save(diffuse_path, optimize=True)

    normal = Image.open(io.BytesIO(embedded_image_bytes(glb, normal_image))).convert(
        "RGB"
    )
    if max(normal.size) > maximum_dimension:
        normal.thumbnail(
            (maximum_dimension, maximum_dimension),
            Image.Resampling.LANCZOS,
        )
    normal_scale = float(material.get("normalTexture", {}).get("scale", 1.0))
    if not math.isfinite(normal_scale) or normal_scale < 0.0:
        raise ValueError("source normalTexture scale is invalid")
    normal_array = np.asarray(normal, dtype=np.float32) / 255.0
    tangent_x = (normal_array[:, :, 0] * 2.0 - 1.0) * normal_scale
    tangent_y = (normal_array[:, :, 1] * 2.0 - 1.0) * normal_scale
    tangent_length = np.sqrt(tangent_x * tangent_x + tangent_y * tangent_y)
    excessive = tangent_length > 1.0
    tangent_x[excessive] /= tangent_length[excessive]
    tangent_y[excessive] /= tangent_length[excessive]
    tangent_z = np.sqrt(np.maximum(0.0, 1.0 - tangent_x**2 - tangent_y**2))
    normal_array = np.stack(
        (
            tangent_x * 0.5 + 0.5,
            -tangent_y * 0.5 + 0.5,
            tangent_z * 0.5 + 0.5,
        ),
        axis=2,
    )
    normal = Image.fromarray(
        np.rint(np.clip(normal_array, 0.0, 1.0) * 255.0).astype(np.uint8),
        "RGB",
    )
    normal_path = output_dir / f"{file_stem}_n.png"
    normal.save(normal_path, optimize=True)

    metallic_roughness = Image.open(
        io.BytesIO(embedded_image_bytes(glb, metallic_roughness_image))
    ).convert("RGB")
    pbr_size = (specular_dimension, specular_dimension)
    if metallic_roughness.size != pbr_size:
        metallic_roughness = metallic_roughness.resize(
            pbr_size,
            Image.Resampling.LANCZOS,
        )
    pbr_array = np.asarray(metallic_roughness, dtype=np.uint8)
    metallic_factor = float(pbr.get("metallicFactor", 1.0))
    roughness_factor = float(pbr.get("roughnessFactor", 1.0))
    if (
        not math.isfinite(metallic_factor)
        or not 0.0 <= metallic_factor <= 1.0
        or not math.isfinite(roughness_factor)
        or not 0.0 <= roughness_factor <= 1.0
    ):
        raise ValueError("source metallic or roughness factor is invalid")
    metalness = np.clip(
        pbr_array[:, :, 2].astype(np.float32) / 255.0 * metallic_factor,
        0.0,
        1.0,
    )
    roughness = np.clip(
        pbr_array[:, :, 1].astype(np.float32) / 255.0 * roughness_factor,
        0.0,
        1.0,
    )

    if diffuse.size != pbr_size:
        base_for_specular = np.asarray(
            diffuse.resize(pbr_size, Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
    else:
        base_for_specular = diffuse_array
    base_luminance = (
        linear_lut[base_for_specular[:, :, 0]] * 0.2126
        + linear_lut[base_for_specular[:, :, 1]] * 0.7152
        + linear_lut[base_for_specular[:, :, 2]] * 0.0722
    )
    specular_f0 = 0.04 * (1.0 - metalness) + base_luminance * metalness
    specular_array = np.zeros((*pbr_size[::-1], 3), dtype=np.uint8)
    specular_array[:, :, 0] = np.rint(
        np.clip(specular_f0, 0.0, 1.0) * 255.0
    ).astype(np.uint8)
    specular_array[:, :, 1] = np.rint((1.0 - roughness) * 255.0).astype(
        np.uint8
    )
    specular = Image.fromarray(specular_array, "RGB")
    specular_path = output_dir / f"{file_stem}_s.png"
    specular.save(specular_path, optimize=True)

    metalness_image = Image.fromarray(
        np.rint(metalness * 255.0).astype(np.uint8),
        "L",
    )
    if metalness_image.size != (metalness_dimension, metalness_dimension):
        metalness_image = metalness_image.resize(
            (metalness_dimension, metalness_dimension),
            Image.Resampling.LANCZOS,
        )
    metalness_path = output_dir / f"{file_stem}_m.png"
    metalness_image.save(metalness_path, optimize=True)

    return (
        {
            "diffuse": diffuse_path,
            "normal": normal_path,
            "specular": specular_path,
            "metalness": metalness_path,
        },
        {
            "alphaMode": alpha_mode,
            "doubleSided": bool(material.get("doubleSided", False)),
            "baseColorFactor": base_color_factor.astype(float).tolist(),
            "normalScale": normal_scale,
            "metallicFactor": metallic_factor,
            "roughnessFactor": roughness_factor,
            "packedMetallicRoughnessChannels": {
                "red": "unused (not referenced as occlusion by source material)",
                "green": "roughness",
                "blue": "metalness",
            },
            "roughness": {
                "minimum": float(roughness.min()),
                "maximum": float(roughness.max()),
                "mean": float(roughness.mean()),
            },
            "metalness": {
                "minimum": float(metalness.min()),
                "maximum": float(metalness.max()),
                "mean": float(metalness.mean()),
            },
            "fo4Mapping": {
                "specularRed": "dielectric/metal F0 intensity",
                "specularGreen": "1 - roughness",
                "environmentMaskRed": "metalness",
                "normalGreen": "inverted for FO4",
            },
            "outputDimensions": {
                "diffuse": list(diffuse.size),
                "normal": list(normal.size),
                "specular": list(specular.size),
                "metalness": list(metalness_image.size),
            },
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare role-specific FO4 GLBs and FO4-ready source textures."
        )
    )
    parser.add_argument("--asset", required=True)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "config" / "pipeline.json",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "config"
        / "source_manifest.json",
    )
    parser.add_argument(
        "--work",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "work",
    )
    options = parser.parse_args()

    config = json.loads(options.config.read_text(encoding="utf-8"))
    manifest = json.loads(options.manifest.read_text(encoding="utf-8"))
    if config.get("schema_version") != 2:
        raise ValueError("pipeline config must use schema_version 2")
    if manifest.get("schema_version") != 2:
        raise ValueError("source manifest must use schema_version 2")

    matches = [
        asset for asset in config.get("assets", []) if asset.get("id") == options.asset
    ]
    if len(matches) != 1:
        parser.error(
            f"asset {options.asset!r} must identify exactly one configured asset"
        )
    asset = matches[0]
    artifact_role = asset.get("artifact_role")
    if artifact_role not in {"wearable_armor", "misc_item"}:
        raise ValueError(
            f"asset {options.asset!r} has unsupported artifact_role "
            f"{artifact_role!r}"
        )
    source_key = asset["source"]
    sources = manifest.get("sources", {})
    if source_key not in sources:
        raise ValueError(
            f"asset {options.asset!r} references unknown source {source_key!r}"
        )
    source_entry = sources[source_key]
    project_root = options.config.resolve().parents[1]
    source = resolve_source_path(project_root, source_entry["path"])
    if not source.is_file():
        parser.error(f"input GLB not found: {source}")

    mesh_config = config["mesh"]
    texture_config = config["textures"]
    namespace = config["identity"]["asset_namespace"]
    file_stem = asset["file_stem"]
    material_path = f"Materials\\{namespace}\\{file_stem}.bgsm"

    glb, positions, normals, uvs, indices = source_arrays(source)
    declared_extensions = sorted(glb.document.get("extensionsUsed", []))
    required_extensions = sorted(glb.document.get("extensionsRequired", []))
    actual_extensions = sorted(materialized_extensions(glb.document))
    if required_extensions:
        raise ValueError(
            f"source requires unsupported glTF extensions: {required_extensions}"
        )
    if actual_extensions:
        raise ValueError(
            "source contains extension payloads that need an explicit conversion "
            f"policy: {actual_extensions}"
        )
    source_bytes = source.stat().st_size
    source_hash = file_sha256(source)
    source_vertices = int(positions.shape[0])
    source_triangles = int(indices.size // 3)
    if (
        source_bytes != source_entry["bytes"]
        or source_hash != source_entry["sha256"]
        or source_vertices != source_entry["vertices"]
        or source_triangles != source_entry["triangles"]
    ):
        raise ValueError(
            f"source identity for {source_key!r} differs from source_manifest.json"
        )

    asset_work = options.work.resolve() / asset["id"]
    asset_work.mkdir(parents=True, exist_ok=True)
    wearable_path: Path | None = None
    fitted_positions: np.ndarray | None = None
    if artifact_role == "wearable_armor":
        fitted_positions, fitted_normals = fit_wearable(
            positions,
            normals,
            mesh_config["wearable_fit"],
        )
        wearable = build_glb(
            positions=fitted_positions,
            normals=fitted_normals,
            uvs=uvs,
            indices=indices,
            material_path=material_path,
            wearable=True,
            mesh_name=asset["editor_id"],
            bone_name=mesh_config["bone"],
            bone_transform=mesh_config["bone_transform"],
        )
        wearable_path = asset_work / "wearable.glb"
        save_glb(wearable_path, wearable)

        world_transform = mesh_config["world_transform"]
        world_rotation = np.asarray(
            world_transform["rotation"],
            dtype=np.float64,
        )
        world_translation = (
            np.asarray(
                world_transform["translation_game_units"],
                dtype=np.float64,
            )
            / GAME_UNITS_PER_METER
        )
        world_scale = float(world_transform.get("scale", 1.0))
        world_positions = (
            fitted_positions.astype(np.float64)
            @ world_rotation.T
            * world_scale
            + world_translation
        ).astype(np.float32)
        world_normals = normalized(
            fitted_normals.astype(np.float64) @ world_rotation.T
        ).astype(np.float32)
    else:
        unexpected_wearable_path = asset_work / "wearable.glb"
        if unexpected_wearable_path.is_file():
            unexpected_wearable_path.unlink()
        world_positions, world_normals = fit_world_object(
            positions,
            normals,
            asset["world_fit"],
        )

    world = build_glb(
        positions=world_positions,
        normals=world_normals,
        uvs=uvs,
        indices=indices,
        material_path=material_path,
        wearable=False,
        mesh_name=asset["editor_id"],
        bone_name=mesh_config["bone"],
        bone_transform=mesh_config["bone_transform"],
    )
    world_path = asset_work / "world.glb"
    save_glb(world_path, world)

    texture_paths, pbr_report = extract_textures(
        glb,
        asset_work / "textures",
        file_stem,
        int(texture_config["maximum_dimension"]),
        int(texture_config["specular_dimension"]),
        int(texture_config["metalness_dimension"]),
    )

    result = {
        "assetId": asset["id"],
        "artifactRole": artifact_role,
        "sourceKey": source_key,
        "source": str(source),
        "sourceBytes": source_bytes,
        "sourceSha256": source_hash,
        "vertices": source_vertices,
        "triangles": source_triangles,
        "declaredExtensions": declared_extensions,
        "requiredExtensions": required_extensions,
        "materializedExtensions": actual_extensions,
        "world": str(world_path),
        "world_minimum_game_units": (
            world_positions.min(axis=0) * GAME_UNITS_PER_METER
        ).astype(float).tolist(),
        "world_maximum_game_units": (
            world_positions.max(axis=0) * GAME_UNITS_PER_METER
        ).astype(float).tolist(),
        "textures": {name: str(path) for name, path in texture_paths.items()},
        "pbr": pbr_report,
    }
    if wearable_path is not None and fitted_positions is not None:
        result["wearable"] = str(wearable_path)
        result["wearable_minimum_game_units"] = (
            fitted_positions.min(axis=0) * GAME_UNITS_PER_METER
        ).astype(float).tolist()
        result["wearable_maximum_game_units"] = (
            fitted_positions.max(axis=0) * GAME_UNITS_PER_METER
        ).astype(float).tolist()
    preparation_report = asset_work / "prepare_report.json"
    preparation_report.write_text(
        json.dumps(result, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
