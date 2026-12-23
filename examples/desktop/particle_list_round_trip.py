"""Write a particle list file, read it back, and look at a run's particles.

A particle list states the launch state of every particle: position, velocity,
birth time, species and current, in the ``ionforge-particles 1`` text format.
This script:

1. builds a fan of rays with ``ray_fan`` and writes it to a file;
2. reads the file back and checks that every number is the same;
3. lists the particle lists that the engine's library holds. A beam group
   launches a stored list through ``ParticleListSource``; the engine protocol
   lets a script read the lists of its library and has no call to add one;
4. runs the Einzel lens template and writes the final state of every particle
   of that run to a second file, a table in the same format.

Needs the IonForge desktop app installed. Run::

    python particle_list_round_trip.py [LIBRARY] [--engine PATH] [--out FOLDER]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError
from ionforge.desktop.beam import Asset, Group, ParticleListSource, ray_fan
from ionforge.particles import ParticleList


def main() -> int:
    parser = argparse.ArgumentParser(description="Round-trip a particle list file.")
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--out", default=".", help="folder for the two files")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)
    out = Path(args.out).resolve()
    fan_file = out / "ray-fan.ifp.csv"
    state_file = out / "einzel.state.csv"

    # 11 argon ions of 1 keV from one point, from -2 to +2 degrees about +z.
    fan = ray_fan(
        origin=[0.0, 0.0, -0.015],  # m
        axis=[0.0, 0.0, 1.0],
        u=[1.0, 0.0, 0.0],
        half_angle_deg=2.0,
        n_rays=11,
        energy_ev=1000.0,
        mass_amu=39.948,
        charge_number=1,
    )
    fan.write(fan_file)
    again = ParticleList.read(fan_file)
    if again != fan:
        print("the file did not read back to the same list", file=sys.stderr)
        return 1
    print(f"wrote {fan_file}: {len(again)} rays, read back unchanged")
    print(f"  first ray velocity: {again[0].vx:.1f}, {again[0].vz:.1f} m/s (x, z)")

    with Engine(args.library, executable=args.engine) as engine:
        stored = engine.particle_lists.list()
        print(f"particle lists in the library: {len(stored)}")
        for entry in stored:
            group = Group(
                id="list",
                name=entry.name,
                source=ParticleListSource(asset=Asset.of(entry)),
            )
            print(f"  {entry.name}: {group.source.launched} particles")

        project = engine.projects.create(name="Particle lists")
        templates = {t.name: t for t in engine.models.list_templates()}
        model = engine.models.clone(
            template_id=templates["Einzel Lens"].id, project_id=project.id, name="E"
        )
        run = model.run().wait(timeout=600)
        run.raise_for_status()
        written = run.export_particles(state_file, overwrite=True)

    with open(state_file, encoding="utf-8") as table:
        rows = sum(1 for line in table if not line.startswith("#"))
    print(f"wrote {written.path}: the final state of {rows} particles")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
