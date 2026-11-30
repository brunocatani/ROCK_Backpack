from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


GLB_MAGIC = b"glTF"
GLB_VERSION = 2
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942

COMPONENT_DTYPES = {
    5120: np.dtype("<i1"),
    5121: np.dtype("<u1"),
    5122: np.dtype("<i2"),
    5123: np.dtype("<u2"),
    5125: np.dtype("<u4"),
    5126: np.dtype("<f4"),
}

TYPE_COMPONENTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


@dataclass
class Glb:
    document: dict[str, Any]
    binary: bytes


def load_glb(path: Path) -> Glb:
    raw = path.read_bytes()
    if len(raw) < 20:
        raise ValueError(f"file is too short to be GLB: {path}")

    magic, version, declared_length = struct.unpack_from("<4sII", raw, 0)
    if magic != GLB_MAGIC or version != GLB_VERSION:
        raise ValueError(f"unsupported GLB header in {path}")
    if declared_length != len(raw):
        raise ValueError(
            f"GLB declared length {declared_length} differs from file size {len(raw)}"
        )

    document: dict[str, Any] | None = None
    binary = b""
    offset = 12
    while offset < declared_length:
        chunk_length, chunk_type = struct.unpack_from("<II", raw, offset)
        offset += 8
        chunk = raw[offset : offset + chunk_length]
        offset += chunk_length
        if chunk_type == JSON_CHUNK:
            document = json.loads(chunk.rstrip(b" \x00"))
        elif chunk_type == BIN_CHUNK:
            binary = chunk

    if document is None:
        raise ValueError(f"GLB has no JSON chunk: {path}")
    return Glb(document=document, binary=binary)


def save_glb(path: Path, glb: Glb) -> None:
    document = dict(glb.document)
    buffers = list(document.get("buffers", [{}]))
    if len(buffers) != 1:
        raise ValueError("only one-buffer GLBs are supported")
    buffers[0] = dict(buffers[0])
    buffers[0]["byteLength"] = len(glb.binary)
    buffers[0].pop("uri", None)
    document["buffers"] = buffers

    json_bytes = json.dumps(
        document, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    json_bytes += b" " * ((-len(json_bytes)) % 4)
    binary = glb.binary + b"\x00" * ((-len(glb.binary)) % 4)

    total_length = 12 + 8 + len(json_bytes) + 8 + len(binary)
    output = bytearray(struct.pack("<4sII", GLB_MAGIC, GLB_VERSION, total_length))
    output.extend(struct.pack("<II", len(json_bytes), JSON_CHUNK))
    output.extend(json_bytes)
    output.extend(struct.pack("<II", len(binary), BIN_CHUNK))
    output.extend(binary)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(output)


def accessor_array(glb: Glb, accessor_index: int) -> np.ndarray:
    accessor = glb.document["accessors"][accessor_index]
    if "sparse" in accessor:
        raise ValueError("sparse accessors are not supported")

    view = glb.document["bufferViews"][accessor["bufferView"]]
    if view.get("buffer", 0) != 0:
        raise ValueError("only buffer 0 is supported")

    component_type = accessor["componentType"]
    dtype = COMPONENT_DTYPES.get(component_type)
    if dtype is None:
        raise ValueError(f"unsupported component type {component_type}")
    components = TYPE_COMPONENTS[accessor["type"]]
    count = accessor["count"]
    item_bytes = dtype.itemsize * components
    stride = view.get("byteStride", item_bytes)
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)

    if stride == item_bytes:
        array = np.frombuffer(
            glb.binary,
            dtype=dtype,
            count=count * components,
            offset=offset,
        )
        return array.reshape(count, components).copy()

    result = np.empty((count, components), dtype=dtype)
    for row in range(count):
        start = offset + row * stride
        result[row] = np.frombuffer(
            glb.binary,
            dtype=dtype,
            count=components,
            offset=start,
        )
    return result


class GlbBuilder:
    def __init__(self) -> None:
        self.document: dict[str, Any] = {
            "asset": {
                "version": "2.0",
                "generator": "military_backapack pipeline",
            },
            "buffers": [{"byteLength": 0}],
            "bufferViews": [],
            "accessors": [],
        }
        self.binary = bytearray()

    def add_accessor(
        self,
        values: np.ndarray,
        accessor_type: str,
        component_type: int,
        *,
        target: int | None = None,
        normalized: bool = False,
        include_bounds: bool = False,
    ) -> int:
        expected_components = TYPE_COMPONENTS[accessor_type]
        values = np.ascontiguousarray(values, dtype=COMPONENT_DTYPES[component_type])
        if values.ndim == 1:
            values = values.reshape(-1, expected_components)
        if values.ndim != 2 or values.shape[1] != expected_components:
            raise ValueError(
                f"{accessor_type} requires {expected_components} components, got {values.shape}"
            )

        alignment = max(4, values.dtype.itemsize)
        self.binary.extend(b"\x00" * ((-len(self.binary)) % alignment))
        byte_offset = len(self.binary)
        encoded = values.tobytes(order="C")
        self.binary.extend(encoded)

        view: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": byte_offset,
            "byteLength": len(encoded),
        }
        if target is not None:
            view["target"] = target
        view_index = len(self.document["bufferViews"])
        self.document["bufferViews"].append(view)

        accessor: dict[str, Any] = {
            "bufferView": view_index,
            "byteOffset": 0,
            "componentType": component_type,
            "count": int(values.shape[0]),
            "type": accessor_type,
        }
        if normalized:
            accessor["normalized"] = True
        if include_bounds:
            accessor["min"] = values.min(axis=0).astype(float).tolist()
            accessor["max"] = values.max(axis=0).astype(float).tolist()

        accessor_index = len(self.document["accessors"])
        self.document["accessors"].append(accessor)
        return accessor_index

    def finish(self) -> Glb:
        self.document["buffers"][0]["byteLength"] = len(self.binary)
        return Glb(self.document, bytes(self.binary))


def embedded_image_bytes(glb: Glb, image_index: int) -> bytes:
    image = glb.document["images"][image_index]
    if "bufferView" not in image:
        raise ValueError(f"image {image_index} is not embedded")
    view = glb.document["bufferViews"][image["bufferView"]]
    offset = view.get("byteOffset", 0)
    return glb.binary[offset : offset + view["byteLength"]]
