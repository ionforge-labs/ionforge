"""Launch two ion species through the Einzel lens and compare them.

The beam of a model is a list of groups. Each group has an id, a name and a
source; here both sources are distributions that the app samples: argon and
krypton ions of 1 keV from a small disk, with a spread of directions. The
builders in ``ionforge.desktop.beam`` check every value when it is made.

The Einzel lens template is axisymmetric, so a source frame has two numbers
per vector: (r, z). The reference ray, which places the exit plane, follows
the argon group.

After the run, the script prints the transmission and spot size of each
group, and writes the final state of every particle to a text file.

Needs the IonForge desktop app installed. Run::

    python two_species.py [LIBRARY] [--engine PATH] [--out FOLDER]
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError
from ionforge.desktop.beam import (
    Beam,
    Disk,
    Distribution,
    FixedEnergy,
    FixedTime,
    Frame,
    GaussianDirection,
    Group,
    Separable,
    Species,
)

SPECIES = {"ar": ("Ar+", 39.948), "kr": ("Kr+", 83.798)}


def ion_group(group_id: str, particles: int) -> Group:
    name, mass_amu = SPECIES[group_id]
    return Group(
        id=group_id,
        name=name,
        source=Distribution(
            species=Species(mass_amu=mass_amu, charge_number=1),
            n_particles=particles,
            frame=Frame(origin=[0.0, -0.015], axis=[0.0, 1.0]),  # (r, z), m
            transverse=Separable(
                position=Disk(radius=0.5e-3),  # m
                direction=GaussianDirection.from_fwhm_deg(1.0),
            ),
            energy=FixedEnergy(value_ev=1000.0),
            time=FixedTime(t_s=0.0),
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run two ion species in one beam.")
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--out", default=".", help="folder for the state table")
    parser.add_argument("--particles", type=int, default=100, help="per group")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)
    state_file = Path(args.out).resolve() / "two-species.state.csv"

    # Each group made without a seed gets one that no other group uses.
    beam = Beam([ion_group(key, args.particles) for key in SPECIES])

    with Engine(args.library, executable=args.engine) as engine:
        project = engine.projects.create(name="Two species")
        templates = {t.name: t for t in engine.models.list_templates()}
        model = engine.models.clone(
            template_id=templates["Einzel Lens"].id, project_id=project.id, name="E"
        )
        params = copy.deepcopy(model.params)
        params["beam"] = beam
        params.setdefault("ensemble", {})["reference_ray"] = {
            "mode": "follow_group",
            "group_id": "ar",
        }
        # At the same energy Kr+ is slower than Ar+: give it time to reach the exit.
        params["integrator"] = {**params["integrator"], "t_max": 2e-6}  # s
        model = engine.models.update(model.id, params=params)

        run = model.run().wait(timeout=600)
        run.raise_for_status()
        result = run.result()
        if result.summary is None:
            raise SystemExit(f"run {run.id} has no summary")
        print(
            f"{'group':>6} {'launched':>9} {'transmission':>13} {'spot FWHM (um)':>15}"
        )
        for group in result.summary.groups:
            spot = group.spot_fwhm_m
            shown = "-" if spot is None else f"{spot * 1e6:.1f}"
            print(
                f"{group.name:>6} {group.n_launched:>9} "
                f"{group.transmission:>13.3f} {shown:>15}"
            )

        run.export_particles(state_file, "final", overwrite=True)

    # The table has 4 header lines, then one row for each launched particle.
    # Column 2 is the index of the particle's group, column 4 is 1 if it passed.
    names = [group.name for group in result.summary.groups]
    passed = dict.fromkeys(names, 0)
    with open(state_file, encoding="utf-8") as table:
        for line in table:
            if line.startswith("#"):
                continue
            fields = line.split(",")
            passed[names[int(fields[1])]] += int(fields[3])
    print(f"state table: {state_file}")
    for name, count in passed.items():
        print(f"  {name}: {count} particles passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
