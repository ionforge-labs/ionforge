"""Scan the focus voltage of the Einzel lens template and tabulate the result.

One run per voltage, one after another: the app runs one simulation at a
time and queues the rest, so waiting for each run before starting the next
keeps the table in order and costs nothing. Prints voltage, transmission and
spot size (the FWHM of the beam at the exit plane, ``spot_fwhm_gaussian_m``)
and writes the same table to a CSV file, in SI units. Reading ``result.summary``
raises ``UnusableResult`` for a run whose verdict is not usable, so every
number in the table comes from a usable result.

Needs the IonForge desktop app installed. Run::

    python voltage_scan.py [LIBRARY] [--engine PATH] [--csv FILE]
        [--voltages -4000,-8000,-12000]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from ionforge.desktop import Engine, EngineError, um

DEFAULT_VOLTAGES = "-4000,-8000,-12000,-14000,-16000,-20000"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan the focus voltage of the Einzel lens."
    )
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--csv", default="voltage_scan.csv", help="output file")
    parser.add_argument("--voltages", default=DEFAULT_VOLTAGES, help="volts")
    args = parser.parse_args()
    voltages = [float(v) for v in args.voltages.split(",")]
    Path(args.library).mkdir(exist_ok=True)

    rows: list[tuple[float, float, float | None]] = []
    with Engine(args.library, executable=args.engine) as engine:
        project = engine.projects.create(name="Voltage scan")
        templates = {t.name: t for t in engine.models.list_autopaginate(template=True)}
        model = engine.models.copy(
            template_id=templates["Einzel Lens"].id,
            project_id=project.id,
            name="Einzel scan",
        )
        print(f"{'focus (V)':>10} {'transmission':>13} {'spot FWHM (um)':>15}")
        for volts in voltages:
            model.set_voltage("Focus Electrode", volts)
            run = model.run(expected_revision=model.revision).wait(timeout=600)
            run.raise_for_status()
            summary = run.result().summary
            if summary is None:
                raise SystemExit(f"run {run.id} has no summary")
            spot = summary.spot_fwhm_gaussian_m
            rows.append((volts, summary.transmission, spot))
            shown = "-" if spot is None else f"{spot / um:.1f}"
            print(f"{volts:>10.0f} {summary.transmission:>13.3f} {shown:>15}")

    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["focus_voltage_v", "transmission", "spot_fwhm_gaussian_m"])
        writer.writerows(rows)
    print(f"wrote {Path(args.csv).resolve()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
