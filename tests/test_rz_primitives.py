"""Tests for the R-Z (axisymmetric cross-section) primitives."""

import math

import pytest

from ionforge.geometry import (
    Cylinder,
    Geometry,
    RzLine,
    RzPolygon,
    RzRect,
    SerializedGeometry,
)


def _axisym(**kwargs) -> Geometry:
    return Geometry(bounding_box=(0.04, 0.0, 0.06), symmetry="axisymmetric", **kwargs)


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
            ([(0.01, 0.0), (0.02, 0.0), (0.03, 0.0)], "zero area"),
            ([(0.01, 0.0), (-0.02, 0.0), (0.01, 0.01)], r"points\[1\]"),
        ],
    )
    def test_invalid_input_raises(self, points, match):
        with pytest.raises(ValueError, match=match):
            RzPolygon(points=points)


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
