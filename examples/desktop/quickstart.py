"""Run the Einzel lens template from Python and look at the solved field.

Clones the app's "Einzel Lens" template into a new project, sets the focus
electrode voltage, runs the simulation, prints the transmission, then exports
the solved field as a NumPy ``.npz`` file and prints the shape of each array
in it.

Needs the IonForge desktop app installed. Run::

    python quickstart.py [LIBRARY] [--engine PATH] [--out FOLDER]

LIBRARY is a folder for scripts (default: ./ionforge-library, created if
missing). It must not be the folder the app window has open.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from ionforge.desktop import Engine, EngineError


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Einzel lens template.")
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    parser.add_argument("--out", default=".", help="folder for the field file")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)
    field_file = Path(args.out).resolve() / "einzel-field.npz"

    with Engine(args.library, executable=args.engine) as engine:
        print(f"IonForge {engine.info.app_version}, library {engine.library}")
        project = engine.projects.create(name="Quickstart")
        templates = engine.models.list_autopaginate(template=True)
        template = next((t for t in templates if t.name == "Einzel Lens"), None)
        if template is None:
            raise SystemExit("this app has no Einzel Lens template")
        model = engine.models.copy(
            template_id=template.id, project_id=project.id, name="Einzel"
        )
        # The snapshot keeps the revision this write made, so the run starts
        # only if nobody changed the model in between.
        model.set_voltage("Focus Electrode", -1500.0)  # V
        run = model.run(expected_revision=model.revision).wait(timeout=600)
        run.raise_for_status()

        # result() returns for any verdict; reading result.summary raises
        # UnusableResult when the verdict is not usable.
        result = run.result()
        print(f"verdict: {result.verdict.state}")
        summary = result.summary
        if summary is None:
            raise SystemExit(f"run {run.id} has no summary")
        print(f"transmission: {summary.transmission:.3f}")

        run.export_field(field_file, overwrite=True)

    print(f"field file: {field_file}")
    with np.load(field_file) as field:
        for name in field.files:
            value = field[name]
            shape = value.shape if isinstance(value, np.ndarray) else "not an array"
            print(f"  {name}: {shape}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc!r}", file=sys.stderr)
        sys.exit(1)
