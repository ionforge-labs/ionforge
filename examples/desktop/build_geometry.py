"""Build an Einzel lens in Python, then simulate it in the desktop app.

The lens is three rings, each drawn as its cross-section in the (r, z)
half-plane with ``RzRect``. An axisymmetric model needs R-Z primitives: a
geometry of 3-D mesh primitives (``Cylinder``, ``AnnularDisk`` and so on) is
stored, but the app refuses to run it. The beam and solver settings come from
the app's "Einzel Lens" template: its parameters hold the whole beam (every
group in full) and the reference ray, so they are passed on as they are.

Needs the IonForge desktop app installed. Run::

    python build_geometry.py [LIBRARY] [--engine PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError
from ionforge.geometry import Geometry, RzRect


def einzel_lens(focus_volts: float) -> Geometry:
    # The outline is revolved about z, so x and y are the domain's diameter.
    geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
    for name, z0, volts in [
        ("entry", -0.011, 0.0),
        ("focus", -0.003, focus_volts),
        ("exit", 0.005, 0.0),
    ]:
        geo.add(RzRect(r=(0.005, 0.015), z=(z0, z0 + 0.005), voltage=volts, name=name))
    return geo


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build an Einzel lens and simulate it."
    )
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)

    with Engine(args.library, executable=args.engine) as engine:
        project = engine.projects.create(name="Built in Python")
        geometry = engine.geometries.create(
            project_id=project.id, name="Einzel (R-Z)", geometry_data=einzel_lens(-700)
        )
        templates = {t.name: t for t in engine.models.list_templates()}
        params = dict(templates["Einzel Lens"].params or {})
        # A 1 keV ion needs about 0.7 us to cross this 6 cm domain; allow 2 us.
        params["integrator"] = dict(params.get("integrator") or {}, t_max=2e-6)
        model = engine.models.create(
            project_id=project.id,
            name="Einzel (R-Z)",
            geometry_id=geometry.id,
            params=params,
        )
        print(f"geometry {geometry.name}: {geometry.group_count} electrodes")

        run = model.run().wait(timeout=600)
        run.raise_for_status()
        summary = run.result().summary
        if summary is None:
            raise SystemExit(f"run {run.id} has no summary")
        print(f"transmission: {summary.transmission:.3f}")
        if summary.spot_fwhm_m is not None:
            print(f"spot size (FWHM): {summary.spot_fwhm_m * 1e6:.1f} um")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
