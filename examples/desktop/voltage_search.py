"""Find the focus voltage that gives the smallest spot, with a 1-D search.

Objective: the spot size at the exit plane, the FWHM of the transmitted beam
(``spot_fwhm_gaussian_m`` in the run summary), as a function of the focus
electrode voltage of the Einzel lens template. A golden-section search narrows the
bracket [--low, --high] until it is shorter than --tolerance volts or
--max-runs runs are spent. It assumes one minimum inside the bracket.

Each run traces a finite number of particles, so the spot size carries
statistical noise. Each beam group has a fixed random seed, so the same voltage
gives the same answer and the objective is smooth; with more particles the
minimum moves less between seeds, and each run takes longer.

The particle count is a field of each beam group. ``beam.groups`` is
replaced whole by a patch, so the script reads the model's groups, changes
the count in each, and sends them all back.

Needs the IonForge desktop app installed. Run::

    python voltage_search.py [LIBRARY] [--engine PATH]
"""

from __future__ import annotations

import argparse
import copy
import math
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError, Model, um

INVPHI = (math.sqrt(5) - 1) / 2


def spot_size(model: Model, volts: float) -> float:
    model.set_voltage("Focus Electrode", volts)
    run = model.run(expected_revision=model.revision).wait(timeout=600)
    run.raise_for_status()
    summary = run.result().summary
    if summary is None or summary.spot_fwhm_gaussian_m is None:
        raise SystemExit(f"run {run.id} has no spot size: too few particles passed")
    spot = summary.spot_fwhm_gaussian_m
    print(f"  focus {volts:9.1f} V -> spot FWHM {spot / um:8.2f} um")
    return spot


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Search the focus voltage for the smallest spot."
    )
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--low", type=float, default=-20000.0, help="volts")
    parser.add_argument("--high", type=float, default=-8000.0, help="volts")
    parser.add_argument("--tolerance", type=float, default=200.0, help="volts")
    parser.add_argument("--max-runs", type=int, default=16)
    parser.add_argument("--particles", type=int, default=200)
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)

    with Engine(args.library, executable=args.engine) as engine:
        project = engine.projects.create(name="Voltage search")
        templates = {t.name: t for t in engine.models.list_autopaginate(template=True)}
        model = engine.models.copy(
            template_id=templates["Einzel Lens"].id, project_id=project.id, name="E"
        )
        groups = copy.deepcopy(model.params["beam"]["groups"])
        for group in groups:
            if group["source"]["kind"] == "distribution":
                group["source"]["n_particles"] = args.particles
        model = model.update(params={"beam": {"groups": groups}})

        a, b = args.low, args.high
        c, d = b - INVPHI * (b - a), a + INVPHI * (b - a)
        fc, fd = spot_size(model, c), spot_size(model, d)
        runs = 2
        while b - a > args.tolerance and runs < args.max_runs:
            if fc < fd:
                b, d, fd = d, c, fc
                c = b - INVPHI * (b - a)
                fc = spot_size(model, c)
            else:
                a, c, fc = c, d, fd
                d = a + INVPHI * (b - a)
                fd = spot_size(model, d)
            runs += 1
        best, spot = (c, fc) if fc < fd else (d, fd)

    print(f"best focus voltage: {best:.0f} V (bracket now [{a:.0f}, {b:.0f}] V)")
    print(f"spot FWHM there: {spot / um:.2f} um after {runs} runs")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
