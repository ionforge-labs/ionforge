"""Tests for the R-Z (axisymmetric cross-section) primitives."""

import math

import numpy as np
import pytest

from ionforge.geometry import (
    Cylinder,
    Geometry,
    RzLine,
    RzPolygon,
    RzRect,
    SerializedGeometry,
    primitives,
)


def _axisym(**kwargs) -> Geometry:
    return Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric", **kwargs)


def _segments(sg: SerializedGeometry, group_name: str) -> list[tuple]:
    """Return each face of a group as ((r0, z0), (r1, z1))."""
    pos = {v.id: v.position for v in sg.vertices}
    faces = {f.id: f for f in sg.faces}
    group = next(g for g in sg.groups if g.name == group_name)
    out = []
    for fid in group.face_ids or []:
        a, b = (pos[vid] for vid in faces[fid].vertex_ids)
        out.append(((a[0], a[2]), (b[0], b[2])))
    return out


class TestRzLine:
    def test_mesh_is_one_two_vertex_face(self):
        mesh = RzLine(start=(0.01, 0.0), end=(0.01, 0.02)).mesh("l", z_offset=0.0)
        assert len(mesh.vertices) == 2
        assert len(mesh.edges) == 1
        assert len(mesh.faces) == 1
        assert mesh.faces[0].vertex_ids == ["l_v0", "l_v1"]
        assert mesh.faces[0].edge_ids == ["l_e0"]
        assert mesh.edges[0].face_ids == ["l_f0"]

    def test_vertices_in_rz_half_plane_with_z_offset(self):
        mesh = RzLine(start=(0.002, 0.001), end=(0.008, 0.003)).mesh("l", z_offset=0.1)
        assert mesh.vertices[0].position == pytest.approx([0.002, 0.0, 0.101])
        assert mesh.vertices[1].position == pytest.approx([0.008, 0.0, 0.103])

    def test_stores_validated_floats(self):
        line = RzLine(start=(0, 1), end=(2, 3), voltage=5.0, name="cone")
        assert line.start == (0.0, 1.0)
        assert line.end == (2.0, 3.0)
        assert line.voltage == 5.0
        assert line.name == "cone"

    @pytest.mark.parametrize(
        ("start", "end", "match"),
        [
            ((0.01, 0.0), (0.01, 0.0), "must differ"),
            ((0.0, 0.0), (0.0, 0.01), "on the axis"),
            ((-0.01, 0.0), (0.01, 0.0), "radius must be >= 0"),
            ((0.01, math.nan), (0.01, 0.0), "finite"),
            ((0.01, math.inf), (0.01, 0.0), "finite"),
            ((0.01,), (0.01, 0.0), r"\(r, z\) pair"),
            ((0.01, 0.0, 0.0), (0.01, 0.0), r"\(r, z\) pair"),
            ((True, 0.0), (0.01, 0.0), r"\(r, z\) pair"),
            ("ab", (0.01, 0.0), r"\(r, z\) pair"),
        ],
    )
    def test_invalid_input_raises(self, start, end, match):
        with pytest.raises(ValueError, match=match):
            RzLine(start=start, end=end)


class TestRzRect:
    def test_outline_corners_in_order(self):
        mesh = RzRect(r=(0.005, 0.015), z=(0.0, 0.005)).mesh("r", z_offset=0.0)
        corners = [(v.position[0], v.position[2]) for v in mesh.vertices]
        assert corners == [(0.005, 0.0), (0.015, 0.0), (0.015, 0.005), (0.005, 0.005)]
        assert all(v.position[1] == 0.0 for v in mesh.vertices)

    def test_closed_outline_has_four_segments(self):
        mesh = RzRect(r=(0.005, 0.015), z=(0.0, 0.005)).mesh("r", z_offset=0.0)
        assert len(mesh.faces) == 4
        assert len(mesh.edges) == 4
        assert [f.vertex_ids for f in mesh.faces] == [
            ["r_v0", "r_v1"],
            ["r_v1", "r_v2"],
            ["r_v2", "r_v3"],
            ["r_v3", "r_v0"],
        ]

    def test_solid_rod_on_axis_allowed(self):
        rect = RzRect(r=(0.0, 0.002), z=(0.0, 0.01))
        assert rect.r == (0.0, 0.002)

    @pytest.mark.parametrize(
        ("r", "z", "match"),
        [
            ((0.015, 0.005), (0.0, 0.005), "low < high"),
            ((0.005, 0.005), (0.0, 0.005), "low < high"),
            ((0.005, 0.015), (0.005, 0.0), "low < high"),
            ((-0.001, 0.015), (0.0, 0.005), "inner radius must be >= 0"),
            ((0.005, math.nan), (0.0, 0.005), "finite"),
            ((0.005,), (0.0, 0.005), r"\(low, high\) pair"),
            ((0.005, 0.015), None, r"\(low, high\) pair"),
        ],
    )
    def test_invalid_input_raises(self, r, z, match):
        with pytest.raises(ValueError, match=match):
            RzRect(r=r, z=z)


class TestRzPolygon:
    def test_triangle_mesh(self):
        poly = RzPolygon(points=[(0.01, 0.0), (0.02, 0.0), (0.01, 0.01)])
        mesh = poly.mesh("p", z_offset=0.0)
        assert len(mesh.vertices) == 3
        assert len(mesh.faces) == 3
        assert mesh.faces[-1].vertex_ids == ["p_v2", "p_v0"]

    @pytest.mark.parametrize(
        ("points", "match"),
        [
            ([(0.01, 0.0), (0.02, 0.0)], "at least 3"),
            ([(0.01, 0.0), (0.01, 0.0), (0.02, 0.01)], "coincide"),
            ([(0.01, 0.0), (0.02, 0.0), (0.01, 0.01), (0.01, 0.0)], "coincide"),
            ([(0.01, 0.0), (0.02, 0.0), (0.03, 0.0)], "doubles back"),
            ([(0.01, 0.0), (-0.02, 0.0), (0.01, 0.01)], r"points\[1\]"),
            (
                [(0.0, 0.0), (2.0, 1.0), (2.0, 0.0), (0.0, 2.0)],
                r"crosses itself: segment points\[0\]-points\[1\]",
            ),
            (
                [(0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (1.0, 1.0)],
                r"doubles back on itself at points\[1\]",
            ),
            (
                [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0), (0.5, 2.0)],
                r"points\[0\] and points\[3\] coincide",
            ),
            (
                [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (1.0, 0.0), (0.0, 2.0)],
                "crosses itself",
            ),
            ([(0.1, 0.3), (0.7, 2.1), (1.3, 3.9)], "near-zero area"),
            ([(0.0, 0.0), (1.0, 1.0), (2.0, 2.0 + 1e-12)], "near-zero area"),
        ],
    )
    def test_invalid_input_raises(self, points, match):
        with pytest.raises(ValueError, match=match):
            RzPolygon(points=points)

    def test_tiny_valid_outlines_accepted(self):
        assert RzRect(r=(0.0, 1e-300), z=(0.0, 1.0)).r == (0.0, 1e-300)
        assert RzRect(r=(0.0, 1e-300), z=(0.0, 1e-300)).z == (0.0, 1e-300)
        tri = RzPolygon(points=[(1e-200, 0.0), (2e-200, 0.0), (1e-200, 1e-200)])
        assert len(tri.points) == 3

    def test_huge_valid_outlines_accepted(self):
        rect = RzRect(r=(0.0, 1e308), z=(-1e308, 1e308))
        assert rect.z == (-1e308, 1e308)
        tri = RzPolygon(points=[(0.0, -1e308), (1e308, 0.0), (0.0, 1e308)])
        assert len(tri.points) == 3

    def test_large_outline_needs_few_exact_side_tests(self, monkeypatch):
        exact_test = primitives._segments_touch
        calls = 0

        def counting(*args):
            nonlocal calls
            calls += 1
            return exact_test(*args)

        monkeypatch.setattr(primitives, "_segments_touch", counting)
        n = 5000
        circle = [
            (
                0.02 + 0.01 * math.cos(2 * math.pi * k / n),
                0.01 * math.sin(2 * math.pi * k / n),
            )
            for k in range(n)
        ]
        assert len(RzPolygon(points=circle).points) == n
        assert calls <= 4 * n

        circle[1234], circle[1235] = circle[1235], circle[1234]
        with pytest.raises(ValueError, match=r"segment points\[1233\]-points\[1234\]"):
            RzPolygon(points=circle)

    def test_skinny_but_valid_triangle_accepted(self):
        RzPolygon(points=[(0.0, 0.0), (1.0, 0.0), (0.5, 1e-6)])

    def test_collinear_middle_corner_allowed(self):
        poly = RzPolygon(points=[(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (1.0, 1.0)])
        assert len(poly.points) == 4

    def test_clockwise_input_is_reversed_to_counter_clockwise(self):
        cw = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]
        poly = RzPolygon(points=cw)
        assert poly.points == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]

    def test_counter_clockwise_input_is_kept(self):
        ccw = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        assert RzPolygon(points=ccw).points == ccw

    def test_rect_is_counter_clockwise(self):
        pts = RzRect(r=(1.0, 2.0), z=(0.0, 1.0)).points
        twice_area = sum(
            r0 * z1 - r1 * z0
            for (r0, z0), (r1, z1) in zip(pts, pts[1:] + pts[:1], strict=True)
        )
        assert twice_area > 0


class TestNumpyInput:
    def test_numpy_scalars_accepted_as_floats(self):
        line = RzLine(start=(np.float32(0.5), np.int64(0)), end=(np.float64(1), 2))
        assert line.start == (0.5, 0.0)
        assert line.end == (1.0, 2.0)
        assert all(type(v) is float for v in (*line.start, *line.end))

    def test_numpy_array_pairs_accepted(self):
        rect = RzRect(r=np.array([0.005, 0.015]), z=np.array([0, 5]))
        assert rect.r == (0.005, 0.015)
        assert rect.z == (0.0, 5.0)

    def test_numpy_array_of_points_accepted(self):
        pts = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
        poly = RzPolygon(points=pts)
        assert poly.points == [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]
        assert all(type(v) is float for p in poly.points for v in p)

    @pytest.mark.parametrize(
        "value",
        [
            np.array([True, False]),
            (np.bool_(True), 0.0),
            np.array([[0.0, 1.0]]),
            np.array([0.0, 1.0, 2.0]),
            np.array(["a", "b"]),
        ],
    )
    def test_invalid_numpy_input_raises(self, value):
        with pytest.raises(ValueError, match=r"\(r, z\) pair"):
            RzLine(start=value, end=(1.0, 1.0))

    def test_negative_zero_radius_normalised(self):
        assert math.copysign(1.0, RzLine((-0.0, 0.0), (1.0, 0.0)).start[0]) == 1.0


class TestBuilder:
    def test_rz_primitive_needs_axisymmetric_geometry(self):
        geo = Geometry(bounding_box=(0.1, 0.1, 0.1))
        with pytest.raises(ValueError, match="symmetry='axisymmetric'"):
            geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), name="tube"))

    def test_rz_line_needs_axisymmetric_geometry(self):
        geo = Geometry(bounding_box=(0.1, 0.1, 0.1), symmetry="planar")
        with pytest.raises(ValueError, match="RzLine 'wall'"):
            geo.add(RzLine(start=(0.01, 0.0), end=(0.01, 0.02), name="wall"))

    def test_groups_carry_name_and_voltage(self):
        geo = _axisym()
        geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), voltage=-700, name="mid"))
        geo.add(RzLine(start=(0.02, 0.0), end=(0.02, 0.01), voltage=0, name="wall"))
        sg = geo.to_serialized_geometry()
        assert [(g.name, g.voltage, len(g.face_ids or [])) for g in sg.groups] == [
            ("mid", -700, 4),
            ("wall", 0, 1),
        ]
        assert sg.validate_consistency() == []

    def test_z_argument_offsets_primitive(self):
        geo = _axisym()
        geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), name="tube"), z=0.01)
        sg = geo.to_serialized_geometry()
        assert sorted({v.position[2] for v in sg.vertices}) == pytest.approx(
            [0.01, 0.015]
        )

    def test_3d_primitive_in_axisymmetric_geometry_unchanged(self):
        geo = _axisym()
        geo.add(Cylinder(r=0.01, length=0.01, voltage=0, n_segments=4, name="cyl"))
        assert geo.to_serialized_geometry().validate_consistency() == []

    def test_mixes_with_existing_primitives(self):
        geo = _axisym()
        geo.add(Cylinder(r=0.01, length=0.01, voltage=0, n_segments=4, name="cyl"))
        geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), voltage=1, name="tube"))
        sg = geo.to_serialized_geometry()
        assert sg.validate_consistency() == []
        assert len({v.id for v in sg.vertices}) == len(sg.vertices)

    def test_json_round_trip(self):
        geo = _axisym()
        geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), voltage=-700, name="mid"))
        geo.add(RzLine(start=(0.0, 0.02), end=(0.01, 0.03), voltage=5, name="cone"))
        geo.add(
            RzPolygon(
                points=[(0.01, 0.04), (0.02, 0.04), (0.015, 0.05)],
                voltage=0,
                name="ring",
            )
        )
        sg = geo.to_serialized_geometry()
        payload = sg.model_dump_json(by_alias=True)
        reloaded = SerializedGeometry.model_validate_json(payload)
        assert reloaded == sg
        assert reloaded.validate_consistency() == []
        dumped = sg.model_dump(by_alias=True, mode="json")
        assert dumped["symmetry"] == "axisymmetric"
        assert all(len(f["vertexIds"]) == 2 for f in dumped["faces"])


class TestEinzelLens:
    """Three thick tubes: grounded, focusing, grounded, along z."""

    R_IN = 0.005
    R_OUT = 0.015
    LENGTH = 0.005
    TUBES = (("in", -0.011, 0.0), ("mid", -0.003, -700.0), ("out", 0.005, 0.0))

    def _build(self) -> SerializedGeometry:
        geo = _axisym()
        for name, z0, volts in self.TUBES:
            geo.add(
                RzRect(
                    r=(self.R_IN, self.R_OUT),
                    z=(z0, z0 + self.LENGTH),
                    voltage=volts,
                    name=name,
                )
            )
        return geo.to_serialized_geometry()

    def test_structure(self):
        sg = self._build()
        assert sg.validate_consistency() == []
        assert len(sg.vertices) == 12
        assert len(sg.edges) == 12
        assert len(sg.faces) == 12
        assert [g.name for g in sg.groups] == ["in", "mid", "out"]
        assert [g.voltage for g in sg.groups] == [0.0, -700.0, 0.0]
        assert all(v.position[1] == 0.0 for v in sg.vertices)

    def test_each_tube_outline(self):
        sg = self._build()
        for name, z0, _ in self.TUBES:
            z1 = z0 + self.LENGTH
            segs = _segments(sg, name)
            expected = [
                ((self.R_IN, z0), (self.R_OUT, z0)),
                ((self.R_OUT, z0), (self.R_OUT, z1)),
                ((self.R_OUT, z1), (self.R_IN, z1)),
                ((self.R_IN, z1), (self.R_IN, z0)),
            ]
            for (a, b), (ea, eb) in zip(segs, expected, strict=True):
                assert a == pytest.approx(ea, abs=1e-15)
                assert b == pytest.approx(eb, abs=1e-15)

    def test_gaps_and_extent(self):
        sg = self._build()
        rs = [v.position[0] for v in sg.vertices]
        zs = [v.position[2] for v in sg.vertices]
        assert min(rs) == pytest.approx(self.R_IN)
        assert max(rs) == pytest.approx(self.R_OUT)
        assert min(zs) == pytest.approx(-0.011)
        assert max(zs) == pytest.approx(0.010)
        ends = [(z0, z0 + self.LENGTH) for _, z0, _ in self.TUBES]
        gaps = [ends[i + 1][0] - ends[i][1] for i in range(len(ends) - 1)]
        assert gaps == pytest.approx([0.003, 0.003])
        bore = [
            s
            for name, _, _ in self.TUBES
            for s in _segments(sg, name)
            if s[0][0] == s[1][0] == self.R_IN
        ]
        assert len(bore) == 3
        assert sum(abs(b[1] - a[1]) for a, b in bore) == pytest.approx(3 * self.LENGTH)
