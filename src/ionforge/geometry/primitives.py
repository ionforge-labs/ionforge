"""Parametric geometry primitives for charged particle optics.

Each 3-D primitive generates a triangulated surface mesh as lists of
Vertex, Edge, and Face objects. The R-Z primitives (``RzLine``,
``RzRect``, ``RzPolygon``) instead describe the cross-section of an
axisymmetric electrode as line segments in the (r, z) half-plane.
Primitives are added to a Geometry via its .add() method.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from .models import Edge, Face, Vertex


def _ring(
    radius: float,
    z: float,
    n: int,
    offset: float = 0.0,
) -> list[list[float]]:
    """Generate n points on a circle at height z."""
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False) + offset
    return [[float(radius * np.cos(a)), float(radius * np.sin(a)), z] for a in angles]


@dataclass
class _MeshResult:
    """Raw mesh output from a primitive's .mesh() method."""

    vertices: list[Vertex]
    edges: list[Edge]
    faces: list[Face]


class Cylinder:
    """Cylindrical surface (open-ended).

    Generates a triangulated lateral surface with no end caps.
    Use AnnularDisk to cap the ends if needed.
    """

    def __init__(
        self,
        r: float,
        length: float,
        voltage: float | None = None,
        name: str = "cylinder",
        n_segments: int = 32,
    ) -> None:
        self.r = r
        self.length = length
        self.voltage = voltage
        self.name = name
        self.n_segments = n_segments

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        n = self.n_segments
        bottom = _ring(self.r, z_offset, n)
        top = _ring(self.r, z_offset + self.length, n)

        vertices = []
        for i, (b, t) in enumerate(zip(bottom, top, strict=True)):
            vertices.append(Vertex(id=f"{prefix}_vb{i}", position=b))
            vertices.append(Vertex(id=f"{prefix}_vt{i}", position=t))

        edges: list[Edge] = []
        faces: list[Face] = []

        for i in range(n):
            j = (i + 1) % n
            bi, ti = i * 2, i * 2 + 1
            bj, tj = j * 2, j * 2 + 1

            vb_i = vertices[bi].id
            vt_i = vertices[ti].id
            vb_j = vertices[bj].id
            vt_j = vertices[tj].id

            f0_id = f"{prefix}_f{i}a"
            f1_id = f"{prefix}_f{i}b"

            e0_id = f"{prefix}_e{i}_bot"
            e1_id = f"{prefix}_e{i}_diag"
            e2_id = f"{prefix}_e{i}_left"
            e3_id = f"{prefix}_e{i}_top"
            e4_id = f"{prefix}_e{i}_right"

            edges.extend(
                [
                    Edge(id=e0_id, v0=vb_i, v1=vb_j, face_ids=[f0_id]),
                    Edge(id=e1_id, v0=vb_j, v1=vt_i, face_ids=[f0_id, f1_id]),
                    Edge(id=e2_id, v0=vt_i, v1=vb_i, face_ids=[f0_id]),
                    Edge(id=e3_id, v0=vt_i, v1=vt_j, face_ids=[f1_id]),
                    Edge(id=e4_id, v0=vt_j, v1=vb_j, face_ids=[f1_id]),
                ]
            )

            faces.extend(
                [
                    Face(
                        id=f0_id,
                        vertex_ids=[vb_i, vb_j, vt_i],
                        edge_ids=[e0_id, e1_id, e2_id],
                    ),
                    Face(
                        id=f1_id,
                        vertex_ids=[vt_i, vt_j, vb_j],
                        edge_ids=[e3_id, e4_id, e1_id],
                    ),
                ]
            )

        return _MeshResult(vertices=vertices, edges=edges, faces=faces)


class AnnularDisk:
    """Flat annular disk (ring with a hole).

    Generates a triangulated ring surface in the xy-plane.
    Use for aperture plates, end caps, etc.
    """

    def __init__(
        self,
        inner_radius: float,
        outer_radius: float,
        voltage: float | None = None,
        name: str = "annular_disk",
        n_segments: int = 32,
    ) -> None:
        self.inner_radius = inner_radius
        self.outer_radius = outer_radius
        self.voltage = voltage
        self.name = name
        self.n_segments = n_segments

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        n = self.n_segments
        inner = _ring(self.inner_radius, z_offset, n)
        outer = _ring(self.outer_radius, z_offset, n)

        vertices = []
        for i, (inn, out) in enumerate(zip(inner, outer, strict=True)):
            vertices.append(Vertex(id=f"{prefix}_vi{i}", position=inn))
            vertices.append(Vertex(id=f"{prefix}_vo{i}", position=out))

        edges: list[Edge] = []
        faces: list[Face] = []

        for i in range(n):
            j = (i + 1) % n
            ii, oi = i * 2, i * 2 + 1
            ij, oj = j * 2, j * 2 + 1

            vi_i = vertices[ii].id
            vo_i = vertices[oi].id
            vi_j = vertices[ij].id
            vo_j = vertices[oj].id

            f0_id = f"{prefix}_f{i}a"
            f1_id = f"{prefix}_f{i}b"

            e0_id = f"{prefix}_e{i}_inner"
            e1_id = f"{prefix}_e{i}_diag"
            e2_id = f"{prefix}_e{i}_left"
            e3_id = f"{prefix}_e{i}_outer"
            e4_id = f"{prefix}_e{i}_right"

            edges.extend(
                [
                    Edge(id=e0_id, v0=vi_i, v1=vi_j, face_ids=[f0_id]),
                    Edge(id=e1_id, v0=vi_j, v1=vo_i, face_ids=[f0_id, f1_id]),
                    Edge(id=e2_id, v0=vo_i, v1=vi_i, face_ids=[f0_id]),
                    Edge(id=e3_id, v0=vo_i, v1=vo_j, face_ids=[f1_id]),
                    Edge(id=e4_id, v0=vo_j, v1=vi_j, face_ids=[f1_id]),
                ]
            )

            faces.extend(
                [
                    Face(
                        id=f0_id,
                        vertex_ids=[vi_i, vi_j, vo_i],
                        edge_ids=[e0_id, e1_id, e2_id],
                    ),
                    Face(
                        id=f1_id,
                        vertex_ids=[vo_i, vo_j, vi_j],
                        edge_ids=[e3_id, e4_id, e1_id],
                    ),
                ]
            )

        return _MeshResult(vertices=vertices, edges=edges, faces=faces)


class Cone:
    """Conical (tapered) surface.

    Generates a triangulated lateral surface from bottom_radius to
    top_radius. Set one radius to 0 for a pointed cone (the tip
    collapses to a single vertex).
    """

    def __init__(
        self,
        bottom_radius: float,
        top_radius: float,
        length: float,
        voltage: float | None = None,
        name: str = "cone",
        n_segments: int = 32,
    ) -> None:
        self.bottom_radius = bottom_radius
        self.top_radius = top_radius
        self.length = length
        self.voltage = voltage
        self.name = name
        self.n_segments = n_segments

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        n = self.n_segments

        if self.top_radius == 0.0:
            return self._mesh_pointed(prefix, z_offset, tip_at_top=True)
        if self.bottom_radius == 0.0:
            return self._mesh_pointed(prefix, z_offset, tip_at_top=False)

        bottom = _ring(self.bottom_radius, z_offset, n)
        top = _ring(self.top_radius, z_offset + self.length, n)

        vertices = []
        for i, (b, t) in enumerate(zip(bottom, top, strict=True)):
            vertices.append(Vertex(id=f"{prefix}_vb{i}", position=b))
            vertices.append(Vertex(id=f"{prefix}_vt{i}", position=t))

        edges: list[Edge] = []
        faces: list[Face] = []

        for i in range(n):
            j = (i + 1) % n
            bi, ti = i * 2, i * 2 + 1
            bj, tj = j * 2, j * 2 + 1

            vb_i = vertices[bi].id
            vt_i = vertices[ti].id
            vb_j = vertices[bj].id
            vt_j = vertices[tj].id

            f0_id = f"{prefix}_f{i}a"
            f1_id = f"{prefix}_f{i}b"

            e0_id = f"{prefix}_e{i}_bot"
            e1_id = f"{prefix}_e{i}_diag"
            e2_id = f"{prefix}_e{i}_left"
            e3_id = f"{prefix}_e{i}_top"
            e4_id = f"{prefix}_e{i}_right"

            edges.extend(
                [
                    Edge(id=e0_id, v0=vb_i, v1=vb_j, face_ids=[f0_id]),
                    Edge(id=e1_id, v0=vb_j, v1=vt_i, face_ids=[f0_id, f1_id]),
                    Edge(id=e2_id, v0=vt_i, v1=vb_i, face_ids=[f0_id]),
                    Edge(id=e3_id, v0=vt_i, v1=vt_j, face_ids=[f1_id]),
                    Edge(id=e4_id, v0=vt_j, v1=vb_j, face_ids=[f1_id]),
                ]
            )

            faces.extend(
                [
                    Face(
                        id=f0_id,
                        vertex_ids=[vb_i, vb_j, vt_i],
                        edge_ids=[e0_id, e1_id, e2_id],
                    ),
                    Face(
                        id=f1_id,
                        vertex_ids=[vt_i, vt_j, vb_j],
                        edge_ids=[e3_id, e4_id, e1_id],
                    ),
                ]
            )

        return _MeshResult(vertices=vertices, edges=edges, faces=faces)

    def _mesh_pointed(
        self, prefix: str, z_offset: float, *, tip_at_top: bool
    ) -> _MeshResult:
        n = self.n_segments

        if tip_at_top:
            ring_r = self.bottom_radius
            ring_z = z_offset
            tip_z = z_offset + self.length
        else:
            ring_r = self.top_radius
            ring_z = z_offset + self.length
            tip_z = z_offset

        ring_pts = _ring(ring_r, ring_z, n)
        tip_pos = [0.0, 0.0, tip_z]

        vertices = [Vertex(id=f"{prefix}_tip", position=tip_pos)]
        for i, pt in enumerate(ring_pts):
            vertices.append(Vertex(id=f"{prefix}_vr{i}", position=pt))

        edges: list[Edge] = []
        faces: list[Face] = []

        for i in range(n):
            j = (i + 1) % n
            ri = i + 1  # +1 because tip is index 0
            rj = j + 1

            vr_i = vertices[ri].id
            vr_j = vertices[rj].id
            v_tip = vertices[0].id

            f_id = f"{prefix}_f{i}"
            e0_id = f"{prefix}_e{i}_ring"
            e1_id = f"{prefix}_e{i}_spoke_l"
            e2_id = f"{prefix}_e{i}_spoke_r"

            edges.extend(
                [
                    Edge(id=e0_id, v0=vr_i, v1=vr_j, face_ids=[f_id]),
                    Edge(id=e1_id, v0=vr_j, v1=v_tip, face_ids=[f_id]),
                    Edge(id=e2_id, v0=v_tip, v1=vr_i, face_ids=[f_id]),
                ]
            )

            faces.append(
                Face(
                    id=f_id,
                    vertex_ids=[vr_i, vr_j, v_tip],
                    edge_ids=[e0_id, e1_id, e2_id],
                )
            )

        return _MeshResult(vertices=vertices, edges=edges, faces=faces)


class Sphere:
    """UV-sphere surface.

    Generates a triangulated sphere using latitude/longitude subdivision.
    The poles use triangle fans; the middle bands use quad strips split
    into triangles.
    """

    def __init__(
        self,
        r: float,
        voltage: float | None = None,
        name: str = "sphere",
        n_segments: int = 32,
        n_rings: int = 16,
    ) -> None:
        self.r = r
        self.voltage = voltage
        self.name = name
        self.n_segments = n_segments
        self.n_rings = n_rings

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        n_seg = self.n_segments
        n_ring = self.n_rings
        r = self.r
        cz = z_offset  # sphere centered at (0, 0, z_offset)

        vertices: list[Vertex] = []
        v_id_map: dict[tuple[int, int], str] = {}

        # South pole
        south_id = f"{prefix}_south"
        vertices.append(Vertex(id=south_id, position=[0.0, 0.0, cz - r]))

        # Latitude rings (excluding poles)
        for ring_i in range(1, n_ring):
            phi = np.pi * ring_i / n_ring  # 0=north, pi=south
            ring_z = cz - r * np.cos(phi)  # south pole at bottom
            ring_r = r * np.sin(phi)
            for seg_j in range(n_seg):
                theta = 2 * np.pi * seg_j / n_seg
                x = float(ring_r * np.cos(theta))
                y = float(ring_r * np.sin(theta))
                vid = f"{prefix}_v{ring_i}_{seg_j}"
                v_id_map[(ring_i, seg_j)] = vid
                vertices.append(Vertex(id=vid, position=[x, y, float(ring_z)]))

        # North pole
        north_id = f"{prefix}_north"
        vertices.append(Vertex(id=north_id, position=[0.0, 0.0, cz + r]))

        edges: list[Edge] = []
        faces: list[Face] = []
        fi = 0

        def _add_tri(va: str, vb: str, vc: str) -> None:
            nonlocal fi
            f_id = f"{prefix}_f{fi}"
            ea = f"{prefix}_e{fi}_a"
            eb = f"{prefix}_e{fi}_b"
            ec = f"{prefix}_e{fi}_c"
            edges.extend(
                [
                    Edge(id=ea, v0=va, v1=vb, face_ids=[f_id]),
                    Edge(id=eb, v0=vb, v1=vc, face_ids=[f_id]),
                    Edge(id=ec, v0=vc, v1=va, face_ids=[f_id]),
                ]
            )
            faces.append(Face(id=f_id, vertex_ids=[va, vb, vc], edge_ids=[ea, eb, ec]))
            fi += 1

        # South pole fan (ring_i=1 connects to south pole)
        # Ring index 1 is closest to south pole (phi = pi/n_ring)
        for j in range(n_seg):
            j_next = (j + 1) % n_seg
            _add_tri(south_id, v_id_map[(1, j)], v_id_map[(1, j_next)])

        # Middle bands
        for ring_i in range(1, n_ring - 1):
            for j in range(n_seg):
                j_next = (j + 1) % n_seg
                v00 = v_id_map[(ring_i, j)]
                v01 = v_id_map[(ring_i, j_next)]
                v10 = v_id_map[(ring_i + 1, j)]
                v11 = v_id_map[(ring_i + 1, j_next)]
                _add_tri(v00, v10, v01)
                _add_tri(v01, v10, v11)

        # North pole fan (ring_i=n_ring-1 connects to north pole)
        last_ring = n_ring - 1
        for j in range(n_seg):
            j_next = (j + 1) % n_seg
            _add_tri(v_id_map[(last_ring, j)], north_id, v_id_map[(last_ring, j_next)])

        return _MeshResult(vertices=vertices, edges=edges, faces=faces)


RzPoint = tuple[float, float]
"""An ``(r, z)`` point in metres: radius first, axial position second."""

RzPointLike = Sequence[float] | np.ndarray

_MIN_RELATIVE_AREA = Fraction(1, 10**9)


def _real(x: object) -> float | None:
    """Return *x* as a float if it is a real number other than a boolean."""
    if isinstance(x, (bool, np.bool_)) or not isinstance(x, numbers.Real):
        return None
    return float(x)


def _finite_pair(value: object, what: str, shape: str) -> tuple[float, float]:
    """Validate a pair of finite real numbers and return it as floats.

    Accepts any sequence or 1-D array of two real numbers, including NumPy
    scalars. Booleans and strings are rejected.
    """
    bad = f"{what} must be a {shape} pair of numbers, got {value!r}"
    if isinstance(value, np.ndarray):
        if value.shape != (2,):
            raise ValueError(bad)
        items = list(value)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        items = list(value)
    else:
        raise ValueError(bad)
    if len(items) != 2:
        raise ValueError(bad)
    a, b = _real(items[0]), _real(items[1])
    if a is None or b is None:
        raise ValueError(bad)
    if not (math.isfinite(a) and math.isfinite(b)):
        msg = f"{what} must be finite, got {value!r}"
        raise ValueError(msg)
    return (a, b)


def _rz_point(value: object, what: str) -> RzPoint:
    """Validate an ``(r, z)`` point with ``r >= 0``."""
    r, z = _finite_pair(value, what, "(r, z)")
    if r < 0.0:
        msg = f"{what} radius must be >= 0, got {r}"
        raise ValueError(msg)
    return (r + 0.0, z)


def _rz_range(value: object, what: str) -> tuple[float, float]:
    """Validate a ``(low, high)`` range with ``low < high``."""
    low, high = _finite_pair(value, what, "(low, high)")
    if not low < high:
        msg = f"{what} must satisfy low < high, got {value!r}"
        raise ValueError(msg)
    return (low, high)


_ExactPoint = tuple[Fraction, Fraction]


def _orient(a: _ExactPoint, b: _ExactPoint, c: _ExactPoint) -> Fraction:
    """Twice the signed area of triangle *abc*; positive when counter-clockwise."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _within_box(a: _ExactPoint, b: _ExactPoint, p: _ExactPoint) -> bool:
    """True if *p* lies in the axis-aligned box spanned by *a* and *b*."""
    in_r = min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
    in_z = min(a[1], b[1]) <= p[1] <= max(a[1], b[1])
    return in_r and in_z


def _segments_touch(
    a: _ExactPoint, b: _ExactPoint, c: _ExactPoint, d: _ExactPoint
) -> bool:
    """True if closed segments *ab* and *cd* share at least one point."""
    d1, d2 = _orient(c, d, a), _orient(c, d, b)
    d3, d4 = _orient(a, b, c), _orient(a, b, d)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    return (
        (d1 == 0 and _within_box(c, d, a))
        or (d2 == 0 and _within_box(c, d, b))
        or (d3 == 0 and _within_box(a, b, c))
        or (d4 == 0 and _within_box(a, b, d))
    )


def _touching_sides(
    pts: list[RzPoint], exact: list[_ExactPoint]
) -> tuple[int, int] | None:
    """Return ``(i, j)``, ``i < j``, for two non-adjacent sides that touch, if any.

    Side ``k`` runs from point ``k`` to point ``k + 1``. Sides are swept in
    order of lowest r, and only sides whose bounding boxes overlap reach the
    exact test.
    """
    n = len(pts)
    boxes = []
    for k in range(n):
        (r0, z0), (r1, z1) = pts[k], pts[(k + 1) % n]
        boxes.append((min(r0, r1), max(r0, r1), min(z0, z1), max(z0, z1)))

    # Float box tests are exact: Fraction(x) preserves the order of floats.
    active: list[int] = []
    for i in sorted(range(n), key=lambda k: boxes[k][0]):
        r_lo, _, z_lo, z_hi = boxes[i]
        active = [j for j in active if boxes[j][1] >= r_lo]
        for j in active:
            if (i - j) % n in (1, n - 1):
                continue
            if boxes[j][2] > z_hi or boxes[j][3] < z_lo:
                continue
            if _segments_touch(
                exact[i], exact[(i + 1) % n], exact[j], exact[(j + 1) % n]
            ):
                return (min(i, j), max(i, j))
        active.append(i)
    return None


def _check_simple_outline(pts: list[RzPoint]) -> Fraction:
    """Refuse outlines that are not simple polygons; return exact signed 2 * area.

    Uses exact rational arithmetic so that tiny but valid outlines do not
    underflow to zero area.
    """
    n = len(pts)
    first_seen: dict[RzPoint, int] = {}
    for j, p in enumerate(pts):
        i = first_seen.setdefault(p, j)
        if i != j:
            msg = f"points[{i}] and points[{j}] coincide at {pts[i]!r}"
            raise ValueError(msg)

    exact = [(Fraction(r), Fraction(z)) for r, z in pts]
    for i in range(n):
        a, b, c = exact[i - 1], exact[i], exact[(i + 1) % n]
        dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
        if _orient(a, b, c) == 0 and dot < 0:
            msg = (
                f"outline doubles back on itself at points[{i}] {pts[i]!r} "
                f"(between points[{(i - 1) % n}] and points[{(i + 1) % n}])"
            )
            raise ValueError(msg)

    pair = _touching_sides(pts, exact)
    if pair is not None:
        i, j = pair
        i1, j1 = (i + 1) % n, (j + 1) % n
        msg = (
            f"outline crosses itself: segment points[{i}]-points[{i1}] "
            f"({pts[i]!r} to {pts[i1]!r}) meets segment "
            f"points[{j}]-points[{j1}] ({pts[j]!r} to {pts[j1]!r})"
        )
        raise ValueError(msg)

    twice_area = sum(
        (_orient(exact[0], exact[i], exact[i + 1]) for i in range(1, n - 1)),
        Fraction(0),
    )
    rs = [p[0] for p in exact]
    zs = [p[1] for p in exact]
    extent = (max(rs) - min(rs)) * (max(zs) - min(zs))
    if extent == 0 or abs(twice_area) <= 2 * _MIN_RELATIVE_AREA * extent:
        msg = (
            "points enclose zero or near-zero area relative to their extent "
            "(the outline is collinear or nearly so)"
        )
        raise ValueError(msg)
    return twice_area


def _mesh_rz_segments(
    points: list[RzPoint],
    prefix: str,
    z_offset: float,
    *,
    closed: bool,
) -> _MeshResult:
    """Emit one 2-vertex face (and its edge) per segment of an R-Z path.

    Vertices sit in the y = 0 half-plane: ``position = [r, 0, z]``.
    """
    vertices = [
        Vertex(id=f"{prefix}_v{i}", position=[r, 0.0, z + z_offset])
        for i, (r, z) in enumerate(points)
    ]
    n_segments = len(points) if closed else len(points) - 1

    edges: list[Edge] = []
    faces: list[Face] = []
    for i in range(n_segments):
        v0 = vertices[i].id
        v1 = vertices[(i + 1) % len(points)].id
        f_id = f"{prefix}_f{i}"
        e_id = f"{prefix}_e{i}"
        edges.append(Edge(id=e_id, v0=v0, v1=v1, face_ids=[f_id]))
        faces.append(Face(id=f_id, vertex_ids=[v0, v1], edge_ids=[e_id]))

    return _MeshResult(vertices=vertices, edges=edges, faces=faces)


class RzLine:
    """Single straight segment in the (r, z) half-plane.

    Describes a thin axisymmetric electrode: a segment at constant r is a
    tube wall, one at constant z is a flat annular plate, and any other
    segment is a conical surface. ``start`` and ``end`` are ``(r, z)``
    pairs in metres. Requires ``symmetry="axisymmetric"`` on the Geometry.
    """

    def __init__(
        self,
        start: RzPointLike,
        end: RzPointLike,
        voltage: float | None = None,
        name: str = "rz_line",
    ) -> None:
        self.start = _rz_point(start, "start")
        self.end = _rz_point(end, "end")
        if self.start == self.end:
            msg = f"start and end must differ, both are {self.start!r}"
            raise ValueError(msg)
        if self.start[0] == 0.0 and self.end[0] == 0.0:
            msg = "segment lies on the axis (r = 0) and encloses no surface"
            raise ValueError(msg)
        self.voltage = voltage
        self.name = name

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        return _mesh_rz_segments([self.start, self.end], prefix, z_offset, closed=False)


class RzPolygon:
    """Closed outline in the (r, z) half-plane.

    Describes a solid axisymmetric electrode by its cross-section. ``points``
    lists the ``(r, z)`` corners in metres, without repeating the first point;
    the outline closes back to it. The outline must be a simple polygon: no
    repeated corner, no crossing or overlapping sides, and an area that is
    not negligible next to its extent.

    The stored ``points`` always run counter-clockwise with r as the first
    (horizontal) axis and z as the second (vertical) axis. A clockwise input
    is reversed, keeping ``points[0]`` first. Requires
    ``symmetry="axisymmetric"`` on the Geometry.
    """

    def __init__(
        self,
        points: Sequence[RzPointLike] | np.ndarray,
        voltage: float | None = None,
        name: str = "rz_polygon",
    ) -> None:
        pts = [_rz_point(p, f"points[{i}]") for i, p in enumerate(points)]
        if len(pts) < 3:
            msg = f"points must have at least 3 corners, got {len(pts)}"
            raise ValueError(msg)
        if _check_simple_outline(pts) < 0:
            pts = [pts[0], *reversed(pts[1:])]
        self.points = pts
        self.voltage = voltage
        self.name = name

    def mesh(self, prefix: str, z_offset: float) -> _MeshResult:
        return _mesh_rz_segments(self.points, prefix, z_offset, closed=True)


class RzRect(RzPolygon):
    """Axis-aligned rectangle in the (r, z) half-plane.

    Describes a thick tube or plate electrode: the solid ring between radii
    ``r = (inner, outer)`` and axial positions ``z = (start, end)``, in
    metres. ``inner`` may be 0 for a solid rod on the axis. The outline runs
    counter-clockwise: (inner, start), (outer, start), (outer, end),
    (inner, end). Requires
    ``symmetry="axisymmetric"`` on the Geometry.
    """

    def __init__(
        self,
        r: RzPointLike,
        z: RzPointLike,
        voltage: float | None = None,
        name: str = "rz_rect",
    ) -> None:
        r_in, r_out = _rz_range(r, "r")
        z0, z1 = _rz_range(z, "z")
        if r_in < 0.0:
            msg = f"r inner radius must be >= 0, got {r_in}"
            raise ValueError(msg)
        self.r = (r_in, r_out)
        self.z = (z0, z1)
        super().__init__(
            [(r_in, z0), (r_out, z0), (r_out, z1), (r_in, z1)],
            voltage=voltage,
            name=name,
        )
