from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from glb_utils import accessor_array, load_glb


def unit(vector: np.ndarray) -> np.ndarray:
    return vector / np.linalg.norm(vector)


def render_view(
    vertices: np.ndarray,
    indices: np.ndarray,
    direction: np.ndarray,
    label: str,
    size: int,
) -> Image.Image:
    forward = unit(direction.astype(np.float64))
    up = np.asarray([0.0, 0.0, 1.0])
    if abs(float(np.dot(forward, up))) > 0.98:
        up = np.asarray([0.0, 1.0, 0.0])
    right = unit(np.cross(forward, up))
    screen_up = unit(np.cross(right, forward))

    centered = vertices - (vertices.min(axis=0) + vertices.max(axis=0)) * 0.5
    screen_x = centered @ right
    screen_y = centered @ screen_up
    depth = centered @ forward

    span = max(float(np.ptp(screen_x)), float(np.ptp(screen_y)))
    scale = (size * 0.82) / max(span, 1.0e-6)
    projected = np.column_stack(
        [
            screen_x * scale + size * 0.5,
            -screen_y * scale + size * 0.52,
        ]
    )

    triangles = indices.reshape(-1, 3)
    points = vertices[triangles]
    face_normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    lengths = np.linalg.norm(face_normals, axis=1)
    valid = lengths > 1.0e-12
    face_normals[valid] /= lengths[valid, None]

    facing = face_normals @ (-forward)
    projected_triangles = projected[triangles]
    signed_area = (
        (projected_triangles[:, 1, 0] - projected_triangles[:, 0, 0])
        * (projected_triangles[:, 2, 1] - projected_triangles[:, 0, 1])
        - (projected_triangles[:, 1, 1] - projected_triangles[:, 0, 1])
        * (projected_triangles[:, 2, 0] - projected_triangles[:, 0, 0])
    )

    visible = valid & (facing > 0.0) & (np.abs(signed_area) > 0.08)
    triangle_depth = depth[triangles].mean(axis=1)
    order = np.flatnonzero(visible)
    order = order[np.argsort(triangle_depth[order])[::-1]]

    image = Image.new("RGB", (size, size), (24, 27, 25))
    draw = ImageDraw.Draw(image)
    light = unit(np.asarray([-0.35, -0.55, 0.76]))
    intensities = np.clip(face_normals @ light, -0.2, 1.0)

    base = np.asarray([104.0, 112.0, 78.0])
    for triangle_index in order:
        shade = 0.52 + 0.48 * float(intensities[triangle_index])
        color = tuple(np.clip(base * shade, 12, 235).astype(np.uint8))
        polygon = [
            (float(x), float(y))
            for x, y in projected_triangles[triangle_index]
        ]
        draw.polygon(polygon, fill=color)

    draw.rectangle((0, 0, size - 1, size - 1), outline=(71, 78, 73), width=2)
    draw.text((14, 12), label, fill=(225, 228, 220))
    return image


def main() -> int:
    parser = argparse.ArgumentParser(description="Render a quick topology preview from GLB.")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--panel-size", type=int, default=640)
    options = parser.parse_args()

    glb = load_glb(options.input)
    primitive = glb.document["meshes"][0]["primitives"][0]
    vertices = accessor_array(
        glb, primitive["attributes"]["POSITION"]
    ).astype(np.float64)
    indices = accessor_array(glb, primitive["indices"]).reshape(-1)

    views = [
        (np.asarray([0.0, 1.0, 0.0]), "rear"),
        (np.asarray([0.0, -1.0, 0.0]), "body side"),
        (np.asarray([-1.0, 0.0, 0.0]), "right"),
        (np.asarray([0.7, 1.0, -0.05]), "three-quarter"),
    ]
    panels = [
        render_view(vertices, indices, direction, label, options.panel_size)
        for direction, label in views
    ]

    output = Image.new(
        "RGB",
        (options.panel_size * 2, options.panel_size * 2),
        (16, 18, 17),
    )
    for index, panel in enumerate(panels):
        output.paste(
            panel,
            (
                (index % 2) * options.panel_size,
                (index // 2) * options.panel_size,
            ),
        )
    options.output.parent.mkdir(parents=True, exist_ok=True)
    output.save(options.output, optimize=True)
    print(
        f"rendered {vertices.shape[0]} vertices / {indices.size // 3} triangles "
        f"to {options.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
