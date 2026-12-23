"""Launch a particle list, and launch the particles of one run in a next run.

A particle list states the launch state of every particle: position, velocity,
birth time, species and current, in the ``ionforge-particles 1`` text format.
This script:

1. builds a fan of rays with ``ray_fan``, writes it to a file and reads the
   file back;
2. imports the file into the engine's library and launches the list from a
   beam group of the Einzel lens template;
3. writes the transmitted particles of that run to a second list file (a
   "continuation" export: each particle in its state at the exit);
4. imports that file and launches it in a second run. Here the second run
   uses the same model, to keep the script short: its particles start at the
   exit of the lens and leave the domain at once (``escaped_domain``). In a
   real study the second model is the next stage of the instrument.

Needs the IonForge desktop app installed. Run::

    python particle_list_round_trip.py [LIBRARY] [--engine PATH] [--out FOLDER]
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError
from ionforge.desktop.beam import Asset, Beam, Group, ParticleListSource, ray_fan
from ionforge.desktop.types import ParticleList as ParticleListEntry
from ionforge.particles import ParticleList


def launch(entry: ParticleListEntry) -> Beam:
    """A beam of one group that launches every particle of a stored list."""
    source = ParticleListSource(asset=Asset.of(entry))
    return Beam([Group(id="list", name=entry.name, source=source)])


def main() -> int:
    parser = argparse.ArgumentParser(description="Round-trip a particle list file.")
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--out", default=".", help="folder for the two files")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)
    out = Path(args.out).resolve()
    fan_file = out / "ray-fan.ifp.csv"
    next_file = out / "einzel-exit.ifp.csv"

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
    if ParticleList.read(fan_file) != fan:
        print("the file did not read back to the same list", file=sys.stderr)
        return 1
    print(f"wrote {fan_file}: {len(fan)} rays, read back unchanged")

    with Engine(args.library, executable=args.engine) as engine:
        # created is False when the library already has these particles.
        imported = engine.particle_lists.import_file(fan_file, name="Ray fan")
        word = "imported" if imported.created else "already in the library"
        print(f"{imported.list.name}: {imported.list.n_particles} particles, {word}")

        project = engine.projects.create(name="Particle lists")
        templates = {t.name: t for t in engine.models.list_templates()}
        model = engine.models.clone(
            template_id=templates["Einzel Lens"].id, project_id=project.id, name="E"
        )
        params = copy.deepcopy(model.params)
        params["beam"] = launch(imported.list)
        # A list has no axis for the exit plane to follow: pin the ray, (r, z).
        params.setdefault("ensemble", {})["reference_ray"] = {
            "mode": "fixed",
            "origin": [0.0, -0.015],
            "direction": [0.0, 1.0],
        }
        model = engine.models.update(model.id, params=params)

        run = model.run().wait(timeout=600)
        run.raise_for_status()
        summary = run.result().summary
        print(f"run 1: {summary.n_transmitted} of {summary.n_launched} transmitted")

        written = run.export_particles(next_file, "continuation", overwrite=True)
        print(f"wrote {written.path}: {written.n_particles} particles at the exit")
        at_exit = ParticleList.read(next_file)
        print(f"  first particle: z = {at_exit[0].z:.4f} m, t = {at_exit[0].t:.3e} s")

        stage = engine.particle_lists.import_file(next_file, name="Einzel exit")
        again = model.run(params={"beam": launch(stage.list)}).wait(timeout=600)
        again.raise_for_status()
        summary = again.result().summary
        print(f"run 2: {summary.n_launched} launched: {summary.termination_by_reason}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
