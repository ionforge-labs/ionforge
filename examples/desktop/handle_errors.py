"""The errors a script meets, each made to happen once, and how to handle them.

1. ``LibraryBusy``: a second engine on a library folder that is already open.
2. ``EngineTimeout`` on ``wait``, then ``cancel``: a long run.
3. ``RunFailed`` from ``raise_for_status`` on that cancelled run.
4. ``BadRequestError``: exporting a file into the library folder.

Every error the SDK raises for the engine is an ``EngineError``.

Needs the IonForge desktop app installed. Run::

    python handle_errors.py [LIBRARY] [--engine PATH]
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

from ionforge.desktop import (
    BadRequestError,
    Engine,
    EngineError,
    EngineTimeout,
    LibraryBusy,
    RunFailed,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Make each common error happen once.")
    parser.add_argument("library", nargs="?", default="ionforge-library")
    parser.add_argument("--engine", help="path of the IonForge app executable")
    args = parser.parse_args()
    Path(args.library).mkdir(exist_ok=True)
    seen = []

    with Engine(args.library, executable=args.engine) as engine:
        try:
            Engine(args.library, executable=args.engine).close()
        except LibraryBusy as exc:
            print(f"1. LibraryBusy: {str(exc).splitlines()[0]}")
            seen.append(1)

        project = engine.projects.create(name="Errors")
        templates = {t.name: t for t in engine.models.list_templates()}
        model = engine.models.clone(
            template_id=templates["Einzel Lens"].id, project_id=project.id, name="E"
        )
        # A beam override of one run is the whole list of groups, each in full.
        beam = copy.deepcopy(model.params["beam"])
        for group in beam["groups"]:
            if group["source"]["kind"] == "distribution":
                group["source"]["n_particles"] = 100_000
        run = model.run(params={"beam": beam})
        try:
            run.wait(timeout=1.0)
        except EngineTimeout as exc:
            print(f"2. EngineTimeout: {exc}; cancelling")
            run.cancel()
            seen.append(2)
        try:
            run.wait(timeout=60).raise_for_status()
        except RunFailed as exc:
            print(f"3. RunFailed: status {exc.status}, reason {exc.error_message!r}")
            seen.append(3)

        done = model.run().wait(timeout=600)
        try:
            done.export_result_file("result", engine.library / "result.json")
        except BadRequestError as exc:
            print(f"4. BadRequestError ({exc.code}): {exc.message}")
            seen.append(4)

    if seen != [1, 2, 3, 4]:
        print(f"expected all four errors, saw {seen}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
