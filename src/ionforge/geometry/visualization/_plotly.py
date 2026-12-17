"""Plotly backend for geometry visualisation."""

from __future__ import annotations

from typing import Any

import numpy as np

from ._common import _GREY, _OUTLINE, PreparedMesh


def render(
    prepared: PreparedMesh,
    *,
    show: bool = True,
    title: str | None = None,
    opacity: float = 1.0,
) -> Any:
    """Render *prepared* mesh using Plotly Mesh3d traces.

    R-Z segments are drawn as line traces: in 2-D (z, r) axes when the
    geometry has no surface faces, otherwise as 3-D lines.
    """
    try:
        import plotly.graph_objects as go  # ty: ignore[unresolved-import]
    except ImportError:
        raise ImportError(
            "plotly is required for the 'plotly' backend. "
            "Install it with: pip install 'ionforge[viz-plotly]'"
        ) from None

    fig = go.Figure()

    if prepared.is_rz_only:
        _add_segment_traces(fig, go, prepared, opacity=opacity, three_d=False)
        fig.update_layout(
            title=title,
            xaxis_title="z (m)",
            yaxis_title="r (m)",
            yaxis={"scaleanchor": "x", "scaleratio": 1},
        )
        if show:
            fig.show()
        return fig

    if not prepared.faces:
        fig.update_layout(title=title or "Empty geometry")
        if show:
            fig.show()
        return fig

    # Group faces by their group index for separate traces
    # Build a mapping: group_index -> list of face indices
    group_face_map: dict[int, list[int]] = {}
    face_group_idx: list[int] = []
    for fi, fd in enumerate(prepared.faces):
        # Find which group this face colour belongs to
        gi = _find_group_index(fd.color, prepared.groups)
        face_group_idx.append(gi)
        group_face_map.setdefault(gi, []).append(fi)

    # One Mesh3d trace per group
    for gi, group in enumerate(prepared.groups):
        fi_list = group_face_map.get(gi, [])
        if not fi_list:
            continue

        # Collect unique vertex indices used by this group's faces
        used_verts: set[int] = set()
        for fi in fi_list:
            used_verts.update(prepared.faces[fi].vertex_indices)
        sorted_verts = sorted(used_verts)
        old_to_new = {old: new for new, old in enumerate(sorted_verts)}

        pos = prepared.positions[sorted_verts]
        i_arr = []
        j_arr = []
        k_arr = []
        for fi in fi_list:
            v0, v1, v2 = prepared.faces[fi].vertex_indices
            i_arr.append(old_to_new[v0])
            j_arr.append(old_to_new[v1])
            k_arr.append(old_to_new[v2])

        fig.add_trace(
            go.Mesh3d(
                x=pos[:, 0],
                y=pos[:, 1],
                z=pos[:, 2],
                i=np.array(i_arr),
                j=np.array(j_arr),
                k=np.array(k_arr),
                color=group.color,
                opacity=opacity,
                name=group.name,
                showlegend=True,
            )
        )

    if prepared.segments:
        _add_segment_traces(fig, go, prepared, opacity=opacity, three_d=True)

    fig.update_layout(
        title=title,
        scene={
            "xaxis_title": "X (m)",
            "yaxis_title": "Y (m)",
            "zaxis_title": "Z (m)",
            "aspectmode": "data",
        },
    )

    if show:
        fig.show()
    return fig


def _add_segment_traces(
    fig: Any,
    go: Any,
    prepared: PreparedMesh,
    *,
    opacity: float,
    three_d: bool,
) -> None:
    """Add one line trace per group for the R-Z segments.

    In 2-D each group gets its own legend entry, drawn over a dark outline.
    """
    by_group: dict[int | None, list[tuple[int, int]]] = {}
    for sd in prepared.segments:
        gi = _find_group_index(sd.color, prepared.groups) if three_d else sd.group_index
        by_group.setdefault(gi, []).append(sd.vertex_indices)

    for gi, pairs in by_group.items():
        xs: list[float | None] = []
        ys: list[float | None] = []
        zs: list[float | None] = []
        for pair in pairs:
            for vi in pair:
                x, y, z = prepared.positions[vi]
                xs.append(float(x))
                ys.append(float(y))
                zs.append(float(z))
            xs.append(None)
            ys.append(None)
            zs.append(None)
        group = prepared.groups[gi] if gi is not None and prepared.groups else None
        color = group.color if group else _GREY
        common = {
            "mode": "lines",
            "opacity": opacity,
            "name": group.name if group else "segments",
            "showlegend": True,
        }
        if three_d:
            fig.add_trace(
                go.Scatter3d(x=xs, y=ys, z=zs, line={"color": color}, **common)
            )
            continue
        legendgroup = f"rz-{gi}"
        fig.add_trace(
            go.Scatter(
                x=zs,
                y=xs,
                mode="lines",
                line={"color": _OUTLINE, "width": 4},
                opacity=opacity,
                legendgroup=legendgroup,
                showlegend=False,
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=zs,
                y=xs,
                line={"color": color, "width": 2},
                legendgroup=legendgroup,
                **common,
            )
        )


def _find_group_index(color: str, groups: list[Any]) -> int:
    """Return the index of the group whose colour matches *color*."""
    for i, g in enumerate(groups):
        if g.color == color:
            return i
    return 0
