# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesh and guide files of ENGINE_CONTRACT sections 4 and 5. numpy only, no bpy."""
from __future__ import annotations

import math
import os
import struct
from dataclasses import dataclass

import numpy as np

from .constants import KIND_CODES

MESH_MAGIC = b"RPMF"
GUIDES_MAGIC = b"RPGF"
VERSION = 1
MESH_HEADER = struct.Struct("<4sIIIQQQ24x")     # 64 bytes: magic, version, flags, header_size, nv, nf, nc
GUIDES_HEADER = struct.Struct("<4s7I")          # 32 bytes: magic, version, flags, header_size, ns, np, record_size, 0
COUNT_LIMIT = 1 << 31

FLAG_CLOSED = 1
FLAG_RADIUS_IN_EDGES = 2
FLAG_MIRRORED = 4

STROKE_RECORD = np.dtype([
    ("id", "<u4"), ("type", "<u4"), ("flags", "<u4"),
    ("strength", "<f4"), ("radius", "<f4"), ("size_multiplier", "<f4"),
    ("first_point", "<u4"), ("point_count", "<u4"), ("reserved", "<u4", (4,))])

_SEAM_CODE = 3
_CODE_KINDS = {code: kind for kind, code in KIND_CODES.items()} | {_SEAM_CODE: 'SEAM'}


class ExchangeError(ValueError):
    """A malformed file. `code` is 'bad_mesh' or 'bad_guides'."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Stroke:
    """One guide stroke in world space."""
    id: int
    kind: str
    closed: bool
    mirrored: bool
    strength: float
    radius: float
    radius_in_edges: bool
    size_multiplier: float
    points: np.ndarray                  # (n, 3) float32
    normals: np.ndarray                 # (n, 3) float32, unit length
    member_ids: tuple[int, ...] = ()    # ids of all drawn strokes joined into this one; not written to the file


def _write_atomic(path: str, chunks) -> None:
    """A file with its final name is always complete (contract section 2)."""
    part = path + ".part"
    with open(part, "wb") as fh:
        for chunk in chunks:
            fh.write(chunk if isinstance(chunk, bytes) else memoryview(chunk).cast("B"))
        fh.flush()
    os.replace(part, path)


def _bytes_of(array: np.ndarray):
    """The array's memory, or b'' because a memoryview of an empty array cannot be cast."""
    return array if array.size else b""


# --------------------------------------------------------------------------------------------- mesh

def write_mesh(path: str, co, corners, offsets) -> None:
    """Write world-space vertices (n, 3), corner vertex indices and face offsets (faces + 1)."""
    co = np.ascontiguousarray(co, "<f4").reshape(-1, 3)
    corners = np.ascontiguousarray(corners, "<u4").ravel()
    offsets = np.ascontiguousarray(offsets, "<u4").ravel()
    if offsets.size < 1 or int(offsets[-1]) != corners.size:
        raise ExchangeError('bad_mesh', "The face offsets do not fit the corners")
    header = MESH_HEADER.pack(MESH_MAGIC, VERSION, 0, MESH_HEADER.size, len(co), offsets.size - 1, corners.size)
    _write_atomic(path, (header, _bytes_of(co), _bytes_of(offsets), _bytes_of(corners)))


def read_mesh(path: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return co (n, 3) float32, corners int32 and offsets int32.

    Checks the structure of the file only. Whether the indices make sense is for the reader's user to decide.
    """
    def bad(text: str) -> ExchangeError:
        return ExchangeError('bad_mesh', f"The mesh file is damaged: {text}")

    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        head = fh.read(MESH_HEADER.size)
        if head[:4] != MESH_MAGIC:
            raise bad("wrong file type")
        if len(head) < MESH_HEADER.size:
            raise bad("it is too short")
        _, version, _flags, header_size, nv, nf, nc = MESH_HEADER.unpack(head)
        if version != VERSION:
            raise bad(f"unknown version {version}")
        if header_size < MESH_HEADER.size:
            raise bad("wrong header size")
        if max(nv, nf, nc) >= COUNT_LIMIT:
            raise bad("too many elements")
        if size < header_size + 12 * nv + 4 * (nf + 1) + 4 * nc:
            raise bad("it is too short")
        fh.seek(header_size)
        co = np.fromfile(fh, "<f4", nv * 3)
        offsets = np.fromfile(fh, "<u4", nf + 1)
        corners = np.fromfile(fh, "<u4", nc)
    if co.size != nv * 3 or offsets.size != nf + 1 or corners.size != nc:
        raise bad("it is too short")
    if offsets[0] != 0 or offsets[-1] != nc or np.any(offsets[1:] < offsets[:-1]):
        raise bad("wrong face offsets")
    return (co.reshape(-1, 3).astype(np.float32, copy=False),
            corners.astype(np.int32, copy=False), offsets.astype(np.int32, copy=False))


# ------------------------------------------------------------------------------------------- guides

def write_guides(path: str, strokes: list[Stroke]) -> int:
    """Write all strokes except SEAM and return how many were written. The reader judges the values."""
    strokes = [s for s in strokes if s.kind in KIND_CODES]
    records = np.zeros(len(strokes), STROKE_RECORD)
    points, normals, first = [], [], 0
    for record, stroke in zip(records, strokes):
        p = np.asarray(stroke.points, "<f4").reshape(-1, 3)
        n = np.asarray(stroke.normals, "<f4").reshape(-1, 3)
        if len(n) != len(p):
            raise ExchangeError('bad_guides', f"Stroke {stroke.id} has {len(p)} points but {len(n)} normals")
        record["id"] = stroke.id
        record["type"] = KIND_CODES[stroke.kind]
        record["flags"] = (FLAG_CLOSED * bool(stroke.closed) | FLAG_RADIUS_IN_EDGES * bool(stroke.radius_in_edges)
                           | FLAG_MIRRORED * bool(stroke.mirrored))
        record["strength"], record["radius"] = stroke.strength, stroke.radius
        record["size_multiplier"] = stroke.size_multiplier
        record["first_point"], record["point_count"] = first, len(p)
        points.append(p)
        normals.append(n)
        first += len(p)
    empty = np.empty((0, 3), "<f4")
    points = np.ascontiguousarray(np.concatenate(points or [empty]))
    normals = np.ascontiguousarray(np.concatenate(normals or [empty]))
    header = GUIDES_HEADER.pack(GUIDES_MAGIC, VERSION, 0, GUIDES_HEADER.size, len(strokes), first,
                                STROKE_RECORD.itemsize, 0)
    _write_atomic(path, (header, records.tobytes(), _bytes_of(points), _bytes_of(normals)))
    return len(strokes)


def read_guides(path: str) -> list[Stroke]:
    """All records in file order, a SEAM record (type 3) included, so that the index is the record index."""
    def bad(text: str) -> ExchangeError:
        return ExchangeError('bad_guides', f"The guides file is damaged: {text}")

    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != GUIDES_MAGIC:
        raise bad("wrong file type")
    if len(data) < GUIDES_HEADER.size:
        raise bad("it is too short")
    _, version, _flags, header_size, count, total, record_size, _ = GUIDES_HEADER.unpack_from(data)
    if version != VERSION:
        raise bad(f"unknown version {version}")
    if header_size < GUIDES_HEADER.size or record_size < STROKE_RECORD.itemsize:
        raise bad("wrong header or record size")
    start = header_size + count * record_size
    if len(data) < start + 24 * total:
        raise bad("it is too short")
    points = np.frombuffer(data, "<f4", 3 * total, start).reshape(-1, 3).astype(np.float32)
    normals = np.frombuffer(data, "<f4", 3 * total, start + 12 * total).reshape(-1, 3).astype(np.float32)
    if not (np.isfinite(points).all() and np.isfinite(normals).all()):
        raise bad("a point or normal is not a number")

    strokes = []
    for index in range(count):
        record = np.frombuffer(data, STROKE_RECORD, 1, header_size + index * record_size)[0]
        kind = _CODE_KINDS.get(int(record["type"]))
        flags, first, n = int(record["flags"]), int(record["first_point"]), int(record["point_count"])
        strength, radius = float(record["strength"]), float(record["radius"])
        multiplier = float(record["size_multiplier"])
        closed = bool(flags & FLAG_CLOSED)
        if kind is None:
            raise bad(f"stroke {index} has an unknown type")
        if first + n > total:
            raise bad(f"stroke {index} points outside the file")
        if n < (4 if closed else 2):
            raise bad(f"stroke {index} has too few points")
        if not (math.isfinite(strength) and math.isfinite(radius) and math.isfinite(multiplier)) or radius < 0.0:
            raise bad(f"stroke {index} has a wrong strength, radius or size")
        if kind == 'DENSITY' and radius == 0.0:
            raise bad(f"density stroke {index} has no radius")
        strokes.append(Stroke(
            id=int(record["id"]), kind=kind, closed=closed, mirrored=bool(flags & FLAG_MIRRORED),
            strength=min(1.0, max(0.0, strength)), radius=radius,
            radius_in_edges=bool(flags & FLAG_RADIUS_IN_EDGES), size_multiplier=min(2.0, max(0.25, multiplier)),
            points=points[first:first + n].copy(), normals=normals[first:first + n].copy()))
    return strokes


# --------------------------------------------------------------------------------------------- sizes

def nominal_edge(area: float, quads: int) -> float:
    """Edge length of a quad when `quads` equal ones cover `area` (contract section 3)."""
    return math.sqrt(max(float(area), 0.0) / max(int(quads), 1))


def surface_area(co, tris) -> float:
    """Total area of the triangles, computed in double precision."""
    co = np.asarray(co, np.float64).reshape(-1, 3)
    tris = np.asarray(tris).reshape(-1, 3)
    a = co[tris[:, 0]]
    cross = np.cross(co[tris[:, 1]] - a, co[tris[:, 2]] - a)
    return 0.5 * float(np.sqrt(np.einsum('ij,ij->i', cross, cross)).sum())
