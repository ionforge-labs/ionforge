"""Tests for ionforge.geometry.visualization."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from ionforge.geometry import AnnularDisk, Cylinder, Geometry, RzLine, RzRect
from ionforge.geometry.visualization._common import (
    prepare_mesh,
    resolve_color_by,
    voltage_to_color,
)

# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _sample_geometry() -> Geometry:
    """Two-group geometry with distinct voltages."""
    geo = Geometry(bounding_box=(0.1, 0.1, 0.2))
    geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube", n_segments=4))
    geo.add(
        AnnularDisk(
            inner_radius=0.005,
            outer_radius=0.01,
            voltage=-200,
            name="plate",
            n_segments=4,
        ),
        z=0.06,
    )
    return geo


def _geometry_with_none_voltage() -> Geometry:
    """Geometry where one group has voltage=None."""
    geo = Geometry(bounding_box=(0.1, 0.1, 0.2))
    geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube", n_segments=4))
    geo.add(
        AnnularDisk(
            inner_radius=0.005,
            outer_radius=0.01,
            voltage=None,
            name="plate",
            n_segments=4,
        ),
        z=0.06,
    )
    return geo


def _rz_geometry() -> Geometry:
    """Axisymmetric geometry made only of R-Z segments."""
    geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
    geo.add(RzRect(r=(0.005, 0.015), z=(0.0, 0.005), voltage=-700, name="tube"))
    geo.add(RzLine(start=(0.02, 0.0), end=(0.02, 0.01), voltage=0, name="wall"))
    return geo


def _mixed_geometry() -> Geometry:
    """Axisymmetric geometry with both triangle faces and R-Z segments."""
    geo = _rz_geometry()
    geo.add(Cylinder(r=0.01, length=0.01, voltage=0, name="cyl", n_segments=4))
    return geo


# ------------------------------------------------------------------
# voltage_to_color
# ------------------------------------------------------------------


class TestVoltageToColor:
    def test_none_is_grey(self) -> None:
        assert voltage_to_color(None, -100, 100) == "#808080"

    def test_zero_is_white_diverging(self) -> None:
        assert voltage_to_color(0.0, -100, 100) == "#ffffff"

    def test_positive_max_is_red(self) -> None:
        c = voltage_to_color(100.0, -100, 100)
        assert c == "#ff0000"

    def test_negative_max_is_blue(self) -> None:
        c = voltage_to_color(-100.0, -100, 100)
        assert c == "#0000ff"

    def test_equal_bounds_returns_white(self) -> None:
        assert voltage_to_color(50.0, 50.0, 50.0) == "#ffffff"

    def test_all_positive_range(self) -> None:
        # vmin=0 vmax=100: voltage=0 → white, voltage=100 → red
        assert voltage_to_color(0.0, 0.0, 100.0) == "#ffffff"
        assert voltage_to_color(100.0, 0.0, 100.0) == "#ff0000"

    def test_all_negative_range(self) -> None:
        # vmin=-100 vmax=0: voltage=-100 → blue, voltage=0 → white
        assert voltage_to_color(-100.0, -100.0, 0.0) == "#0000ff"
        assert voltage_to_color(0.0, -100.0, 0.0) == "#ffffff"


# ------------------------------------------------------------------
# resolve_color_by
# ------------------------------------------------------------------


class TestResolveColorBy:
    def test_explicit_group(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        assert resolve_color_by(sg, "group") == "group"

    def test_explicit_voltage(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        assert resolve_color_by(sg, "voltage") == "voltage"

    def test_auto_all_voltages_set(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        assert resolve_color_by(sg, None) == "voltage"

    def test_auto_some_voltages_none(self) -> None:
        sg = _geometry_with_none_voltage().to_serialized_geometry()
        assert resolve_color_by(sg, None) == "group"

    def test_invalid_raises(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        with pytest.raises(ValueError, match="color_by"):
            resolve_color_by(sg, "invalid")


# ------------------------------------------------------------------
# prepare_mesh
# ------------------------------------------------------------------


class TestPrepareMesh:
    def test_group_coloring(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        pm = prepare_mesh(sg, "group")
        assert len(pm.faces) == len(sg.faces)
        assert len(pm.groups) == 2
        # All faces should use one of the two group colours
        colors = {fd.color for fd in pm.faces}
        group_colors = {g.color for g in pm.groups}
        assert colors <= group_colors

    def test_voltage_coloring(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        pm = prepare_mesh(sg, "voltage")
        # Group with positive voltage → reddish, negative → bluish
        assert pm.groups[0].voltage == 100
        assert pm.groups[1].voltage == -200
        # Colours should differ between the two groups
        assert pm.groups[0].color != pm.groups[1].color

    def test_positions_shape(self) -> None:
        sg = _sample_geometry().to_serialized_geometry()
        pm = prepare_mesh(sg, "group")
        assert pm.positions.shape == (len(sg.vertices), 3)

    def test_empty_geometry(self) -> None:
        geo = Geometry(bounding_box=(0.1, 0.1, 0.2))
        sg = geo.to_serialized_geometry()
        pm = prepare_mesh(sg, "group")
        assert len(pm.faces) == 0
        assert len(pm.groups) == 0

    def test_rz_faces_become_segments(self) -> None:
        sg = _rz_geometry().to_serialized_geometry()
        pm = prepare_mesh(sg, "group")
        assert pm.faces == []
        assert len(pm.segments) == 5
        assert pm.is_rz_only
        assert {sd.color for sd in pm.segments} == {g.color for g in pm.groups}

    def test_mixed_geometry_keeps_faces_and_segments(self) -> None:
        sg = _mixed_geometry().to_serialized_geometry()
        pm = prepare_mesh(sg, "group")
        assert len(pm.faces) == 8
        assert len(pm.segments) == 5
        assert not pm.is_rz_only


# ------------------------------------------------------------------
# Matplotlib backend
# ------------------------------------------------------------------


class TestMatplotlibBackend:
    def test_renders_without_error(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        geo = _sample_geometry()
        fig = geo.visualize(backend="matplotlib", show=False)
        assert fig is not None
        plt.close(fig)

    def test_color_by_voltage(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        geo = _sample_geometry()
        fig = geo.visualize(backend="matplotlib", color_by="voltage", show=False)
        assert fig is not None
        plt.close(fig)

    def test_empty_geometry(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        geo = Geometry(bounding_box=(0.1, 0.1, 0.2))
        fig = geo.visualize(backend="matplotlib", show=False)
        assert fig is not None
        plt.close(fig)

    def test_with_title(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        geo = _sample_geometry()
        fig = geo.visualize(backend="matplotlib", show=False, title="Test Title")
        assert fig is not None
        plt.close(fig)

    def test_rz_geometry_is_2d_rz_plot(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig = _rz_geometry().visualize(backend="matplotlib", show=False)
        (ax,) = fig.axes
        assert ax.name == "rectilinear"
        assert ax.get_xlabel() == "z (m)"
        assert ax.get_ylabel() == "r (m)"
        _outline, lines = ax.collections
        assert len(lines.get_segments()) == 5
        assert ax.get_xlim()[0] <= 0.0 and ax.get_xlim()[1] >= 0.01
        assert ax.get_ylim()[0] <= 0.005 and ax.get_ylim()[1] >= 0.02
        plt.close(fig)

    def test_rz_zero_volt_line_has_dark_outline(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import to_hex

        fig = _rz_geometry().visualize(backend="matplotlib", show=False)
        (ax,) = fig.axes
        outline, lines = ax.collections
        assert to_hex(lines.get_colors()[-1]) == "#ffffff"
        assert {to_hex(c) for c in outline.get_colors()} == {"#000000"}
        assert len(outline.get_segments()) == len(lines.get_segments())
        assert outline.get_linewidth()[0] > lines.get_linewidth()[0]
        wall_patch = ax.get_legend().get_patches()[-1]
        assert to_hex(wall_patch.get_facecolor()) == "#ffffff"
        assert to_hex(wall_patch.get_edgecolor()) == "#000000"
        plt.close(fig)

    def test_mixed_geometry_draws_segments_in_3d(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from mpl_toolkits.mplot3d.art3d import Line3DCollection

        fig = _mixed_geometry().visualize(backend="matplotlib", show=False)
        (ax,) = fig.axes
        assert ax.name == "3d"
        assert any(isinstance(c, Line3DCollection) for c in ax.collections)
        plt.close(fig)


# ------------------------------------------------------------------
# Plotly backend (optional dependency)
# ------------------------------------------------------------------


class TestPlotlyBackend:
    def test_rz_geometry_is_2d_line_traces(self) -> None:
        pytest.importorskip("plotly")
        fig = _rz_geometry().visualize(backend="plotly", show=False)
        assert {t.type for t in fig.data} == {"scatter"}
        legend = [t for t in fig.data if t.showlegend]
        assert [t.name for t in legend] == ["tube", "wall"]
        tube = legend[0]
        assert [x for x in tube.x if x is not None] == pytest.approx(
            [0.0, 0.0, 0.0, 0.005, 0.005, 0.005, 0.005, 0.0]
        )
        assert fig.layout.xaxis.title.text == "z (m)"
        assert fig.layout.yaxis.title.text == "r (m)"

    def test_rz_zero_volt_line_has_dark_outline(self) -> None:
        pytest.importorskip("plotly")
        fig = _rz_geometry().visualize(backend="plotly", show=False)
        wall = next(t for t in fig.data if t.showlegend and t.name == "wall")
        assert wall.line.color == "#ffffff"
        (outline,) = [
            t
            for t in fig.data
            if not t.showlegend and t.legendgroup == wall.legendgroup
        ]
        assert outline.line.color == "#000000"
        assert outline.line.width > wall.line.width
        assert outline.x == wall.x and outline.y == wall.y
        assert fig.data.index(outline) < fig.data.index(wall)

    def test_rz_groups_sharing_a_colour_keep_own_legend_entries(self) -> None:
        pytest.importorskip("plotly")
        geo = _rz_geometry()
        geo.add(RzLine(start=(0.03, 0.0), end=(0.03, 0.01), voltage=0, name="wall2"))
        fig = geo.visualize(backend="plotly", show=False)
        legend = [t for t in fig.data if t.showlegend]
        assert [t.name for t in legend] == ["tube", "wall", "wall2"]
        assert legend[1].line.color == legend[2].line.color
        assert [x for x in legend[2].y if x is not None] == pytest.approx([0.03, 0.03])

    def test_mixed_geometry_adds_3d_lines(self) -> None:
        pytest.importorskip("plotly")
        fig = _mixed_geometry().visualize(backend="plotly", show=False)
        assert sorted(t.type for t in fig.data) == [
            "mesh3d",
            "scatter3d",
            "scatter3d",
        ]


# ------------------------------------------------------------------
# PyVista backend (optional dependency)
# ------------------------------------------------------------------


class TestPyvistaBackend:
    def test_rz_geometry_draws_line_mesh(self) -> None:
        pv = pytest.importorskip("pyvista")
        pv.OFF_SCREEN = True
        plotter = _rz_geometry().visualize(backend="pyvista", show=False)
        assert any(m.n_lines == 5 for _, m in _pyvista_meshes(plotter))
        plotter.close()

    def test_rz_zero_volt_line_has_dark_outline(self) -> None:
        pv = pytest.importorskip("pyvista")
        pv.OFF_SCREEN = True
        plotter = _rz_geometry().visualize(backend="pyvista", show=False)
        (outline, outline_mesh), (lines, lines_mesh) = [
            (a, m) for a, m in _pyvista_meshes(plotter) if m.n_lines == 5
        ]
        assert lines_mesh.cell_data["colors"][-1].tolist() == [255, 255, 255]
        assert outline.prop.color.hex_rgb == "#000000"
        assert outline.prop.line_width > lines.prop.line_width
        assert outline_mesh.n_lines == lines_mesh.n_lines
        plotter.close()

    def test_rz_view_has_z_across_and_r_up(self) -> None:
        pv = pytest.importorskip("pyvista")
        pv.OFF_SCREEN = True
        plotter = _rz_geometry().visualize(backend="pyvista", show=False)
        camera = plotter.camera
        forward = np.subtract(camera.focal_point, camera.position)
        up = np.asarray(camera.up)
        right = np.cross(forward, up)
        assert up / np.linalg.norm(up) == pytest.approx([1.0, 0.0, 0.0])
        assert right / np.linalg.norm(right) == pytest.approx([0.0, 0.0, 1.0])
        plotter.close()

    def test_mixed_geometry_draws_faces_and_lines(self) -> None:
        pv = pytest.importorskip("pyvista")
        pv.OFF_SCREEN = True
        plotter = _mixed_geometry().visualize(backend="pyvista", show=False)
        meshes = [m for _, m in _pyvista_meshes(plotter)]
        assert any(m.n_lines == 5 for m in meshes)
        assert any(m.GetNumberOfPolys() == 8 for m in meshes)
        plotter.close()


def _pyvista_meshes(plotter: Any) -> list[tuple[Any, Any]]:
    """Return ``(actor, dataset)`` for each mesh actor, in the order added."""
    out = []
    for actor in plotter.renderer.actors.values():
        mapper = getattr(actor, "mapper", None)
        if mapper is None or getattr(mapper, "dataset", None) is None:
            continue
        mapper.Update()
        out.append((actor, mapper.dataset))
    return out


# ------------------------------------------------------------------
# Backend dispatch errors
# ------------------------------------------------------------------


class TestBackendErrors:
    def test_unknown_backend_raises(self) -> None:
        geo = _sample_geometry()
        with pytest.raises(ValueError, match="Unknown backend"):
            geo.visualize(backend="nonexistent", show=False)

    def test_invalid_color_by_raises(self) -> None:
        geo = _sample_geometry()
        with pytest.raises(ValueError, match="color_by"):
            geo.visualize(color_by="invalid", show=False)
