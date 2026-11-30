from __future__ import annotations

import argparse
import json
import math
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from prepare_assets import GAME_UNITS_PER_METER, source_arrays


def stable_pca_basis(points: np.ndarray) -> np.ndarray:
    centered = points - points.mean(axis=0)
    covariance = centered.T @ centered / max(points.shape[0] - 1, 1)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    order = np.argsort(eigenvalues)[::-1]
    basis = eigenvectors[:, order]
    for column in range(3):
        vector = basis[:, column]
        dominant = int(np.argmax(np.abs(vector)))
        if vector[dominant] < 0.0:
            basis[:, column] *= -1.0
    if np.linalg.det(basis) < 0.0:
        basis[:, 2] *= -1.0
    return basis


def unique_points(points: np.ndarray, tolerance: float = 1.0e-5) -> np.ndarray:
    quantized = np.round(points / tolerance).astype(np.int64)
    _, indices = np.unique(quantized, axis=0, return_index=True)
    return points[np.sort(indices)]


def fibonacci_directions(count: int) -> np.ndarray:
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    directions = np.empty((count, 3), dtype=np.float64)
    for index in range(count):
        y = 1.0 - 2.0 * ((index + 0.5) / count)
        radius = math.sqrt(max(0.0, 1.0 - y * y))
        angle = golden_angle * index
        directions[index] = [math.cos(angle) * radius, y, math.sin(angle) * radius]
    return directions


def support_reduce(
    points: np.ndarray,
    basis: np.ndarray,
    maximum_points: int,
) -> np.ndarray:
    directions = np.vstack(
        (
            np.identity(3, dtype=np.float64),
            -np.identity(3, dtype=np.float64),
            basis.T,
            -basis.T,
            fibonacci_directions(maximum_points * 4),
        )
    )
    candidates: list[int] = []
    for direction in directions:
        projections = points @ direction
        candidates.append(int(np.argmax(projections)))
        candidates.append(int(np.argmin(projections)))
    candidate_indices = list(dict.fromkeys(candidates))
    if len(candidate_indices) <= maximum_points:
        return points[candidate_indices]

    candidate_points = points[candidate_indices]
    seed_indices: list[int] = []
    for seed_basis in (np.identity(3, dtype=np.float64), basis):
        for axis in range(3):
            projection = candidate_points @ seed_basis[:, axis]
            seed_indices.append(int(np.argmin(projection)))
            seed_indices.append(int(np.argmax(projection)))
    selected = list(dict.fromkeys(seed_indices))
    minimum_distances = np.full(candidate_points.shape[0], np.inf, dtype=np.float64)
    while len(selected) < maximum_points:
        newest = candidate_points[selected[-1]]
        squared = np.sum((candidate_points - newest) ** 2, axis=1)
        minimum_distances = np.minimum(minimum_distances, squared)
        minimum_distances[selected] = -1.0
        next_index = int(np.argmax(minimum_distances))
        if minimum_distances[next_index] <= 0.0:
            break
        selected.append(next_index)
    return candidate_points[selected]


def cell_has_volume(points: np.ndarray) -> bool:
    if points.shape[0] < 4:
        return False
    centered = points - points.mean(axis=0)
    singular_values = np.linalg.svd(centered, compute_uv=False)
    scale = max(float(singular_values[0]), 1.0)
    return singular_values.shape[0] >= 3 and float(singular_values[2]) > scale * 1.0e-5


def convex_hull_2d(points: np.ndarray) -> np.ndarray:
    ordered = sorted(set((float(point[0]), float(point[1])) for point in points))
    if len(ordered) <= 1:
        return np.asarray(ordered, dtype=np.float64)

    def cross(
        origin: tuple[float, float],
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> float:
        return (
            (first[0] - origin[0]) * (second[1] - origin[1])
            - (first[1] - origin[1]) * (second[0] - origin[0])
        )

    lower: list[tuple[float, float]] = []
    for point in ordered:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0.0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(ordered):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0.0:
            upper.pop()
        upper.append(point)
    return np.asarray(lower[:-1] + upper[:-1], dtype=np.float64)


def flood_exterior(background: np.ndarray) -> np.ndarray:
    height, width = background.shape
    exterior = np.zeros_like(background)
    pending: deque[tuple[int, int]] = deque()
    for x in range(width):
        for y in (0, height - 1):
            if background[y, x] and not exterior[y, x]:
                exterior[y, x] = True
                pending.append((y, x))
    for y in range(height):
        for x in (0, width - 1):
            if background[y, x] and not exterior[y, x]:
                exterior[y, x] = True
                pending.append((y, x))
    while pending:
        y, x = pending.popleft()
        for adjacent_y, adjacent_x in (
            (y - 1, x),
            (y + 1, x),
            (y, x - 1),
            (y, x + 1),
        ):
            if (
                0 <= adjacent_y < height
                and 0 <= adjacent_x < width
                and background[adjacent_y, adjacent_x]
                and not exterior[adjacent_y, adjacent_x]
            ):
                exterior[adjacent_y, adjacent_x] = True
                pending.append((adjacent_y, adjacent_x))
    return exterior


def silhouette_holes(
    projected_vertices: np.ndarray,
    triangles: np.ndarray,
    resolution: int,
    minimum_hole_pixels: int,
) -> tuple[np.ndarray, list[dict[str, Any]], dict[str, Any]]:
    height_coordinate = projected_vertices[:, 0]
    width_coordinate = projected_vertices[:, 1]
    minimum = np.asarray(
        [width_coordinate.min(), height_coordinate.min()],
        dtype=np.float64,
    )
    maximum = np.asarray(
        [width_coordinate.max(), height_coordinate.max()],
        dtype=np.float64,
    )
    padding = 8
    usable = resolution - 1 - padding * 2
    scale = usable / (maximum - minimum)
    pixels = np.column_stack(
        (
            (width_coordinate - minimum[0]) * scale[0] + padding,
            (maximum[1] - height_coordinate) * scale[1] + padding,
        )
    )

    image = Image.new("1", (resolution, resolution), 0)
    draw = ImageDraw.Draw(image)
    for triangle in triangles:
        draw.polygon(
            [tuple(pixels[int(vertex)]) for vertex in triangle],
            fill=1,
        )
    source_mask = np.asarray(image, dtype=bool)
    background = ~source_mask
    hole_mask = background & ~flood_exterior(background)

    visited = np.zeros_like(hole_mask)
    holes: list[dict[str, Any]] = []
    for start_y, start_x in zip(*np.nonzero(hole_mask)):
        if visited[start_y, start_x]:
            continue
        visited[start_y, start_x] = True
        pending: deque[tuple[int, int]] = deque([(int(start_y), int(start_x))])
        component: list[tuple[int, int]] = []
        while pending:
            y, x = pending.popleft()
            component.append((y, x))
            for adjacent_y, adjacent_x in (
                (y - 1, x),
                (y + 1, x),
                (y, x - 1),
                (y, x + 1),
            ):
                if (
                    0 <= adjacent_y < resolution
                    and 0 <= adjacent_x < resolution
                    and hole_mask[adjacent_y, adjacent_x]
                    and not visited[adjacent_y, adjacent_x]
                ):
                    visited[adjacent_y, adjacent_x] = True
                    pending.append((adjacent_y, adjacent_x))
        if len(component) < minimum_hole_pixels:
            continue

        ys = np.asarray([point[0] for point in component], dtype=int)
        xs = np.asarray([point[1] for point in component], dtype=int)
        x_min = int(xs.min())
        x_max = int(xs.max())
        y_min = int(ys.min())
        y_max = int(ys.max())
        clearance_pixels = 3
        width_minimum = minimum[0] + (
            x_min - clearance_pixels - padding
        ) / scale[0]
        width_maximum = minimum[0] + (
            x_max + 1 + clearance_pixels - padding
        ) / scale[0]
        height_maximum = maximum[1] - (
            y_min - clearance_pixels - padding
        ) / scale[1]
        height_minimum = maximum[1] - (
            y_max + 1 + clearance_pixels - padding
        ) / scale[1]
        holes.append(
            {
                "areaPixels": len(component),
                "clearancePixels": clearance_pixels,
                "pixelBounds": [x_min, y_min, x_max, y_max],
                "projectionBounds": {
                    "heightMinimum": float(height_minimum),
                    "heightMaximum": float(height_maximum),
                    "widthMinimum": float(width_minimum),
                    "widthMaximum": float(width_maximum),
                },
            }
        )

    preserved_mask = np.zeros_like(hole_mask)
    for hole in holes:
        x_min, y_min, x_max, y_max = hole["pixelBounds"]
        component_region = hole_mask[y_min : y_max + 1, x_min : x_max + 1]
        preserved_mask[y_min : y_max + 1, x_min : x_max + 1] |= component_region
    projection = {
        "resolution": resolution,
        "padding": padding,
        "minimum": minimum,
        "maximum": maximum,
        "scale": scale,
        "sourceMask": source_mask,
        "holeMask": preserved_mask,
    }
    return preserved_mask, holes, projection


def merge_edges(values: list[float], minimum: float, maximum: float) -> np.ndarray:
    span = maximum - minimum
    tolerance = span * 0.002
    result: list[float] = []
    for value in sorted(max(minimum, min(maximum, item)) for item in values):
        if not result or value - result[-1] > tolerance:
            result.append(value)
    result[0] = minimum
    result[-1] = maximum
    return np.asarray(result, dtype=np.float64)


def projected_polygon_mask(
    points: np.ndarray,
    basis: np.ndarray,
    projection: dict[str, Any],
) -> np.ndarray:
    projected = points @ basis[:, :2]
    hull = convex_hull_2d(np.column_stack((projected[:, 1], projected[:, 0])))
    mask = Image.new(
        "1",
        (projection["resolution"], projection["resolution"]),
        0,
    )
    if hull.shape[0] < 3:
        return np.asarray(mask, dtype=bool)
    minimum = projection["minimum"]
    maximum = projection["maximum"]
    scale = projection["scale"]
    padding = projection["padding"]
    pixels = [
        (
            (point[0] - minimum[0]) * scale[0] + padding,
            (maximum[1] - point[1]) * scale[1] + padding,
        )
        for point in hull
    ]
    ImageDraw.Draw(mask).polygon(pixels, fill=1)
    return np.asarray(mask, dtype=bool)


def occupancy_rows(occupancy: np.ndarray) -> list[str]:
    return [
        "".join("#" if value else "." for value in row)
        for row in occupancy[::-1]
    ]


def generate(
    input_path: Path,
    output_path: Path,
    report_path: Path,
    columns: int,
    rows: int,
    maximum_points: int,
    overlap: float,
    minimum_triangles: int,
    silhouette_resolution: int,
    minimum_hole_pixels: int,
    maximum_per_hull_hole_overlap_fraction: float,
    havok_scale: float,
    precision_game_units: float,
    convex_radius_meters: float,
    collision_layer: int,
    material_hash: int,
    mass_kg: float,
    preview_path: Path | None,
) -> dict[str, Any]:
    _, positions, _, _, flat_indices = source_arrays(input_path)
    triangles = flat_indices.reshape(-1, 3).astype(np.int64)
    triangle_points = positions[triangles]

    basis = stable_pca_basis(positions)
    projected_vertices = positions @ basis[:, :2]
    projected_centroids = triangle_points.mean(axis=1) @ basis[:, :2]
    minimum = projected_vertices.min(axis=0)
    maximum = projected_vertices.max(axis=0)
    dimensions = maximum - minimum
    if np.any(dimensions <= 1.0e-6):
        raise ValueError("collision projection has a degenerate dimension")

    hole_mask, holes, projection = silhouette_holes(
        projected_vertices,
        triangles,
        silhouette_resolution,
        minimum_hole_pixels,
    )
    height_edges = list(np.linspace(minimum[0], maximum[0], columns + 1))
    width_edges = list(np.linspace(minimum[1], maximum[1], rows + 1))
    for hole in holes:
        bounds = hole["projectionBounds"]
        height_edges.extend(
            [
                bounds["heightMinimum"],
                (bounds["heightMinimum"] + bounds["heightMaximum"]) * 0.5,
                bounds["heightMaximum"],
            ]
        )
        width_edges.extend(
            [
                bounds["widthMinimum"],
                (bounds["widthMinimum"] + bounds["widthMaximum"]) * 0.5,
                bounds["widthMaximum"],
            ]
        )
    height_edges_array = merge_edges(height_edges, minimum[0], maximum[0])
    width_edges_array = merge_edges(width_edges, minimum[1], maximum[1])
    adaptive_columns = height_edges_array.size - 1
    adaptive_rows = width_edges_array.size - 1
    if adaptive_columns * adaptive_rows > 256:
        raise ValueError(
            "hole-adaptive collision grid exceeds the FO4 256-shape source limit"
        )

    source_occupancy = np.zeros((adaptive_rows, adaptive_columns), dtype=bool)
    generated_occupancy = np.zeros((adaptive_rows, adaptive_columns), dtype=bool)
    assigned_triangles = np.zeros(triangles.shape[0], dtype=bool)
    hulls: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    hull_masks: list[np.ndarray] = []
    preserved_hole_pixels = int(np.count_nonzero(hole_mask))
    maximum_hole_overlap_per_hull = max(
        2,
        int(math.ceil(preserved_hole_pixels * maximum_per_hull_hole_overlap_fraction)),
    )

    def process_cell(
        *,
        row: int,
        column: int,
        height_low: float,
        height_high: float,
        width_low: float,
        width_high: float,
        height_last: bool,
        width_last: bool,
        depth: int,
        subdivision: str,
    ) -> None:
        nonlocal hulls
        height_core = (
            (projected_centroids[:, 0] >= height_low)
            & (
                projected_centroids[:, 0] <= height_high
                if height_last
                else projected_centroids[:, 0] < height_high
            )
        )
        width_core = (
            (projected_centroids[:, 1] >= width_low)
            & (
                projected_centroids[:, 1] <= width_high
                if width_last
                else projected_centroids[:, 1] < width_high
            )
        )
        core = np.flatnonzero(height_core & width_core)
        if core.size == 0:
            return
        source_occupancy[row, column] = True
        height_margin = (height_high - height_low) * overlap
        width_margin = (width_high - width_low) * overlap
        expanded = np.flatnonzero(
            (projected_centroids[:, 0] >= height_low - height_margin)
            & (projected_centroids[:, 0] <= height_high + height_margin)
            & (projected_centroids[:, 1] >= width_low - width_margin)
            & (projected_centroids[:, 1] <= width_high + width_margin)
        )
        points = unique_points(triangle_points[expanded].reshape(-1, 3))
        if core.size < minimum_triangles:
            skipped.append(
                {
                    "row": row,
                    "column": column,
                    "subdivision": subdivision,
                    "reason": "too_few_core_triangles",
                    "coreTriangles": int(core.size),
                }
            )
            return
        if not cell_has_volume(points):
            skipped.append(
                {
                    "row": row,
                    "column": column,
                    "subdivision": subdivision,
                    "reason": "degenerate_point_cloud",
                    "coreTriangles": int(core.size),
                }
            )
            return

        reduced = support_reduce(points, basis, maximum_points)
        if not cell_has_volume(reduced):
            skipped.append(
                {
                    "row": row,
                    "column": column,
                    "subdivision": subdivision,
                    "reason": "degenerate_reduced_cloud",
                    "coreTriangles": int(core.size),
                }
            )
            return
        projected_mask = projected_polygon_mask(reduced, basis, projection)
        hole_overlap_pixels = int(np.count_nonzero(projected_mask & hole_mask))
        used_overlap = overlap
        if hole_overlap_pixels > maximum_hole_overlap_per_hull:
            points = unique_points(triangle_points[core].reshape(-1, 3))
            reduced = support_reduce(points, basis, maximum_points)
            projected_mask = projected_polygon_mask(reduced, basis, projection)
            hole_overlap_pixels = int(np.count_nonzero(projected_mask & hole_mask))
            used_overlap = 0.0
        if hole_overlap_pixels > maximum_hole_overlap_per_hull:
            if depth >= 7 or len(hulls) >= 250:
                skipped.append(
                    {
                        "row": row,
                        "column": column,
                        "subdivision": subdivision,
                        "reason": "terminal_hull_overlaps_preserved_hole",
                        "coreTriangles": int(core.size),
                        "holeOverlapPixels": hole_overlap_pixels,
                        "maximumHoleOverlapPixels": (
                            maximum_hole_overlap_per_hull
                        ),
                    }
                )
                return
            height_fraction = (height_high - height_low) / dimensions[0]
            width_fraction = (width_high - width_low) / dimensions[1]
            if height_fraction >= width_fraction:
                midpoint = (height_low + height_high) * 0.5
                process_cell(
                    row=row,
                    column=column,
                    height_low=height_low,
                    height_high=midpoint,
                    width_low=width_low,
                    width_high=width_high,
                    height_last=False,
                    width_last=width_last,
                    depth=depth + 1,
                    subdivision=subdivision + "0",
                )
                process_cell(
                    row=row,
                    column=column,
                    height_low=midpoint,
                    height_high=height_high,
                    width_low=width_low,
                    width_high=width_high,
                    height_last=height_last,
                    width_last=width_last,
                    depth=depth + 1,
                    subdivision=subdivision + "1",
                )
            else:
                midpoint = (width_low + width_high) * 0.5
                process_cell(
                    row=row,
                    column=column,
                    height_low=height_low,
                    height_high=height_high,
                    width_low=width_low,
                    width_high=midpoint,
                    height_last=height_last,
                    width_last=False,
                    depth=depth + 1,
                    subdivision=subdivision + "0",
                )
                process_cell(
                    row=row,
                    column=column,
                    height_low=height_low,
                    height_high=height_high,
                    width_low=midpoint,
                    width_high=width_high,
                    height_last=height_last,
                    width_last=width_last,
                    depth=depth + 1,
                    subdivision=subdivision + "1",
                )
            return

        generated_occupancy[row, column] = True
        assigned_triangles[core] = True
        hull_masks.append(projected_mask)
        suffix = f"_s{subdivision}" if subdivision else ""
        hulls.append(
            {
                "name": f"pca_grid_r{row:02d}_c{column:02d}{suffix}",
                "cell": [row, column],
                "subdivisionDepth": depth,
                "projectionBounds": {
                    "heightMinimum": height_low,
                    "heightMaximum": height_high,
                    "widthMinimum": width_low,
                    "widthMaximum": width_high,
                },
                "coreTriangles": int(core.size),
                "expandedTriangles": int(expanded.size),
                "sourcePoints": int(points.shape[0]),
                "overlap": used_overlap,
                "holeOverlapPixels": hole_overlap_pixels,
                "points": np.round(
                    reduced * GAME_UNITS_PER_METER,
                    6,
                ).astype(float).tolist(),
            }
        )

    for row in range(adaptive_rows):
        for column in range(adaptive_columns):
            process_cell(
                row=row,
                column=column,
                height_low=float(height_edges_array[column]),
                height_high=float(height_edges_array[column + 1]),
                width_low=float(width_edges_array[row]),
                width_high=float(width_edges_array[row + 1]),
                height_last=column == adaptive_columns - 1,
                width_last=row == adaptive_rows - 1,
                depth=0,
                subdivision="",
            )

    if not hulls:
        raise ValueError("collision generator produced no volumetric hull point clouds")
    coverage = float(np.count_nonzero(assigned_triangles)) / float(triangles.shape[0])
    if coverage < 0.98:
        raise ValueError(f"collision hull triangle coverage is only {coverage:.3%}")

    combined_hull_mask = np.zeros_like(hole_mask)
    for mask in hull_masks:
        combined_hull_mask |= mask
    covered_hole_pixels = int(np.count_nonzero(combined_hull_mask & hole_mask))
    maximum_compound_hole_overlap = max(
        8,
        int(np.count_nonzero(hole_mask) * 0.015),
    )
    if covered_hole_pixels > maximum_compound_hole_overlap:
        raise ValueError(
            f"compound collision with {len(hulls)} hulls covers "
            f"{covered_hole_pixels} preserved hole pixels; "
            f"maximum is {maximum_compound_hole_overlap}"
        )

    collision_document = {
        "schema": "military_backapack.collision_hulls.v1",
        "source": input_path.as_posix(),
        "sourceUnits": "NIF game units",
        "method": "pca_hole_adaptive_grid_support_point_clouds",
        "havokScale": havok_scale,
        "precision": precision_game_units,
        "radius": convex_radius_meters,
        "layer": collision_layer,
        "material": material_hash,
        "mass": mass_kg,
        "hulls": [
            {
                "name": hull["name"],
                "points": hull["points"],
            }
            for hull in hulls
        ],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(collision_document, indent=2) + "\n",
        encoding="utf-8",
    )
    collision_points = np.asarray(
        [point for hull in hulls for point in hull["points"]],
        dtype=np.float64,
    )

    report: dict[str, Any] = {
        "source": input_path.as_posix(),
        "method": collision_document["method"],
        "vertices": int(positions.shape[0]),
        "triangles": int(triangles.shape[0]),
        "pcaBasis": np.round(basis, 8).astype(float).tolist(),
        "projectionBounds": {
            "minimum": minimum.astype(float).tolist(),
            "maximum": maximum.astype(float).tolist(),
            "dimensions": dimensions.astype(float).tolist(),
        },
        "grid": {
            "baseColumns": columns,
            "baseRows": rows,
            "adaptiveColumns": adaptive_columns,
            "adaptiveRows": adaptive_rows,
            "overlap": overlap,
            "heightEdges": height_edges_array.astype(float).tolist(),
            "widthEdges": width_edges_array.astype(float).tolist(),
            "sourceOccupancyTopDown": occupancy_rows(source_occupancy),
            "generatedOccupancyTopDown": occupancy_rows(generated_occupancy),
        },
        "hullCount": len(hulls),
        "maximumPointsPerHull": maximum_points,
        "triangleCoverage": coverage,
        "collisionPointBoundsGameUnits": {
            "minimum": collision_points.min(axis=0).astype(float).tolist(),
            "maximum": collision_points.max(axis=0).astype(float).tolist(),
        },
        "physics": {
            "havokScale": havok_scale,
            "precisionGameUnits": precision_game_units,
            "convexRadiusMeters": convex_radius_meters,
            "collisionLayer": collision_layer,
            "materialHash": material_hash,
            "massKg": mass_kg,
        },
        "silhouette": {
            "resolution": silhouette_resolution,
            "minimumHolePixels": minimum_hole_pixels,
            "preservedHoleCount": len(holes),
            "preservedHolePixels": preserved_hole_pixels,
            "maximumPerHullHoleOverlapFraction": (
                maximum_per_hull_hole_overlap_fraction
            ),
            "maximumPerHullHoleOverlapPixels": maximum_hole_overlap_per_hull,
            "collisionCoveredHolePixels": covered_hole_pixels,
            "maximumAllowedCollisionCoveredHolePixels": maximum_compound_hole_overlap,
            "holes": holes,
        },
        "hulls": [
            {key: value for key, value in hull.items() if key != "points"}
            | {"outputPoints": len(hull["points"])}
            for hull in hulls
        ],
        "skippedCells": skipped,
    }
    if preview_path is not None:
        preview = np.zeros(
            (silhouette_resolution, silhouette_resolution, 3),
            dtype=np.uint8,
        )
        preview[:] = [20, 23, 21]
        preview[projection["sourceMask"]] = [104, 112, 78]
        preview[combined_hull_mask & ~projection["sourceMask"]] = [50, 74, 76]
        for index, hull_mask in enumerate(hull_masks):
            hull_boundary = hull_mask & ~(
                np.roll(hull_mask, 1, axis=0)
                & np.roll(hull_mask, -1, axis=0)
                & np.roll(hull_mask, 1, axis=1)
                & np.roll(hull_mask, -1, axis=1)
            )
            preview[hull_boundary] = (
                [64, 220, 225] if index % 2 == 0 else [82, 160, 235]
            )
        preview[hole_mask] = [220, 48, 48]
        preview[hole_mask & combined_hull_mask] = [255, 210, 64]
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(preview).save(preview_path, optimize=True)
        report["preview"] = preview_path.as_posix()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate hole-preserving compound convex point clouds from a GLB."
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--columns", type=int, default=4)
    parser.add_argument("--rows", type=int, default=5)
    parser.add_argument("--maximum-points", type=int, default=32)
    parser.add_argument("--overlap", type=float, default=0.04)
    parser.add_argument("--minimum-triangles", type=int, default=4)
    parser.add_argument("--silhouette-resolution", type=int, default=512)
    parser.add_argument("--minimum-hole-pixels", type=int, default=500)
    parser.add_argument(
        "--maximum-per-hull-hole-overlap-fraction",
        type=float,
        default=0.001,
    )
    parser.add_argument("--havok-scale", type=float, default=70.0)
    parser.add_argument("--precision-game-units", type=float, default=0.001)
    parser.add_argument("--convex-radius-meters", type=float, default=0.001)
    parser.add_argument("--collision-layer", type=int, default=4)
    parser.add_argument("--material-hash", type=int, default=3839073443)
    parser.add_argument("--mass-kg", type=float, default=2.0)
    options = parser.parse_args()
    if not 2 <= options.columns <= 16 or not 2 <= options.rows <= 16:
        raise ValueError("collision grid dimensions must be between 2 and 16")
    if options.columns * options.rows > 256:
        raise ValueError("collision grid may not exceed 256 cells")
    if not 8 <= options.maximum_points <= 256:
        raise ValueError("maximum points per hull must be between 8 and 256")
    if not 0.0 <= options.overlap <= 0.49:
        raise ValueError("overlap must be between 0.0 and 0.49")
    if options.minimum_triangles < 1:
        raise ValueError("minimum triangles must be positive")
    if not 128 <= options.silhouette_resolution <= 2048:
        raise ValueError("silhouette resolution must be between 128 and 2048")
    if options.minimum_hole_pixels < 1:
        raise ValueError("minimum hole pixels must be positive")
    if (
        not math.isfinite(options.maximum_per_hull_hole_overlap_fraction)
        or not 0.0
        <= options.maximum_per_hull_hole_overlap_fraction
        <= 0.05
    ):
        raise ValueError(
            "maximum per-hull hole overlap fraction must be between 0.0 and 0.05"
        )
    if not math.isfinite(options.havok_scale) or options.havok_scale <= 0.0:
        raise ValueError("Havok scale must be positive")
    if (
        not math.isfinite(options.precision_game_units)
        or options.precision_game_units < 0.0
    ):
        raise ValueError("collision precision must be non-negative")
    if (
        not math.isfinite(options.convex_radius_meters)
        or options.convex_radius_meters < 0.0
    ):
        raise ValueError("convex radius must be non-negative")
    if not 0 <= options.collision_layer <= 255:
        raise ValueError("collision layer must be between 0 and 255")
    if not 0 <= options.material_hash <= 0xFFFFFFFF:
        raise ValueError("material hash must fit in an unsigned 32-bit integer")
    if not math.isfinite(options.mass_kg) or options.mass_kg <= 0.0:
        raise ValueError("collision mass must be positive")

    report = generate(
        options.input.resolve(),
        options.output.resolve(),
        options.report.resolve(),
        options.columns,
        options.rows,
        options.maximum_points,
        options.overlap,
        options.minimum_triangles,
        options.silhouette_resolution,
        options.minimum_hole_pixels,
        options.maximum_per_hull_hole_overlap_fraction,
        options.havok_scale,
        options.precision_game_units,
        options.convex_radius_meters,
        options.collision_layer,
        options.material_hash,
        options.mass_kg,
        options.preview.resolve() if options.preview is not None else None,
    )
    print(
        f"generated {report['hullCount']} collision point clouds with "
        f"{report['triangleCoverage']:.2%} triangle coverage"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
