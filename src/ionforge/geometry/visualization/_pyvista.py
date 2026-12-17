"""PyVista (VTK) backend for geometry visualisation."""

from __future__ import annotations

from typing import Any

import numpy as np

from ._common import PreparedMesh


def render(
    prepared: PreparedMesh,
    *,
    show: bool = True,
    title: str | None = None,
    opacity: float = 1.0,
) -> Any:
    """Render *prepared* mesh using PyVista.

    R-Z segments are drawn as lines in the y = 0 plane; a geometry made only
    of R-Z segments is shown looking along y, at the (r, z) plane.
    """
    try:
        import pyvista as pv  # ty: ignore[unresolved-import]
    except ImportError:
        raise ImportError(
            "pyvista is required for the 'pyvista' backend. "
            "Install it with: pip install 'ionforge[viz-pyvista]'"
        ) from None

    plotter = pv.Plotter(title=title or "ionforge geometry")

    if not prepared.faces and not prepared.segments:
        if show:
            plotter.show()
        return plotter

    if prepared.faces:
        _add_faces(pv, plotter, prepared, opacity=opacity)
    if prepared.segments:
        _add_segments(pv, plotter, prepared, opacity=opacity)

    plotter.add_axes()
    if prepared.is_rz_only:
        plotter.view_xz()

    if show:
        plotter.show()
    return plotter


def _rgb(color: str) -> list[int]:
    """Parse a ``#rrggbb`` colour into 0-255 components."""
    c = color.lstrip("#")
    return [int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)]


def _add_segments(
    pv: Any, plotter: Any, prepared: PreparedMesh, *, opacity: float
) -> None:
    """Add R-Z segments as a line mesh coloured per segment."""
    n = len(prepared.segments)
    lines = np.empty(n * 3, dtype=np.int64)
    colors = np.empty((n, 3), dtype=np.uint8)
    for si, sd in enumerate(prepared.segments):
        lines[si * 3] = 2
        lines[si * 3 + 1] = sd.vertex_indices[0]
        lines[si * 3 + 2] = sd.vertex_indices[1]
        colors[si] = _rgb(sd.color)

    mesh = pv.PolyData(prepared.positions, lines=lines)
    mesh.cell_data["colors"] = colors
    plotter.add_mesh(
        mesh,
        scalars="colors",
        rgb=True,
        opacity=opacity,
        line_width=2,
        show_scalar_bar=False,
    )


def _add_faces(
    pv: Any, plotter: Any, prepared: PreparedMesh, *, opacity: float
) -> None:
    """Add triangular faces as a surface mesh coloured per face."""
    # Build VTK-style face connectivity array: [3, i, j, k, 3, i, j, k, ...]
    n_faces = len(prepared.faces)
    connectivity = np.empty(n_faces * 4, dtype=np.int64)
    face_colors = np.empty((n_faces, 3), dtype=np.uint8)
    for fi, fd in enumerate(prepared.faces):
        offset = fi * 4
        connectivity[offset] = 3
        connectivity[offset + 1] = fd.vertex_indices[0]
        connectivity[offset + 2] = fd.vertex_indices[1]
        connectivity[offset + 3] = fd.vertex_indices[2]
        face_colors[fi] = _rgb(fd.color)

    mesh = pv.PolyData(prepared.positions, connectivity)
    mesh.cell_data["colors"] = face_colors

    plotter.add_mesh(
        mesh,
        scalars="colors",
        rgb=True,
        opacity=opacity,
        show_scalar_bar=False,
    )
