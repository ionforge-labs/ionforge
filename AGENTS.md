# AGENTS.md

Guidance for AI coding assistants (and humans) working in the IonForge SDK.
Everything here is grounded in this repository. Prefer running the commands
below over guessing.

## What this is

IonForge is an open-source charged particle optics toolkit. The SDK lets you:

- build simulation geometry from parametric primitives,
- import/export STL meshes with quality metrics,
- serialize geometry to/from JSON (Pydantic v2 models),
- read and write particle list files, and
- drive the IonForge desktop app from Python (`ionforge.desktop`, engine
  protocol 2.3, IonForge desktop 0.2.0-pre.17 or later).

The SDK computes no physics. Every number of a simulation result comes from
the desktop engine.

## Setup and commands

Python 3.11+. Package manager is `uv`; task runner is `just`.

```bash
uv sync --extra dev        # install with dev dependencies
just check                 # lint + format-check + typecheck + test
just test                  # run the test suite (pytest)
just test tests/foo.py     # pass args through to pytest
just example build_geometry  # run examples/build_geometry.py
just engine-codegen        # regenerate the desktop protocol models
just engine-vendor <file>  # vendor a new protocol file, then regenerate
```

Individual checks: `just lint` (ruff), `just format-check`, `just format`,
`just typecheck` (ty).

### Package extras

- `pandas`: DataFrame accessors for particle lists (adds `pandas`).
- `viz-plotly` / `viz-pyvista`: one visualization backend each.
- `viz`: all visualization backends (matplotlib + plotly + pyvista).

Matplotlib visualization needs no extra when installed via `dev`; for a plain
install, use one of the `viz*` extras.

## Conventions

- **Units are SI**: metres, volts, seconds. Beam energies are in eV (not
  joules). Angles are in radians. Mass is in u (`mass_u`). In
  `ionforge.desktop`, every key that has a unit ends in that unit
  (`max_time_s`, `voltage_v`, `half_angle_rad`), and the SDK converts no value.
  `mm`, `um`, `deg` and `mrad` from `ionforge.desktop` make values readable.
  The `params` reference is `docs/parameters.md`.
- **z is the optical axis.** `Cylinder` and `Cone` extrude along +z;
  `geo.add(prim, z=z0)` places the base at `z = z0`. `AnnularDisk` lies flat at
  `z = z0`; `Sphere` is centred at `z = z0`.
- **x/y are transverse**, centred on the z axis by construction.
- **Absolute coordinates.** The builder does not recentre or auto-fit geometry;
  position every primitive explicitly. Origin is fixed at `(0, 0, 0)`.
- **The builder requires a domain box.** `bounding_box` is mandatory:
  `Geometry(bounding_box=(sx, sy, sz), symmetry=...)`. `symmetry` is one of
  `none`, `axisymmetric`, `planar`.
- **Style**: ruff with line-length 88 and double quotes; `ty` for type
  checking; pytest tests are plain `test_*` functions (no classes required).

## Package map

No top-level `ionforge` import surface; it is a namespace package. Import from
the subpackages:

- `ionforge.geometry`: `Geometry` builder (`add`, `to_serialized_geometry`,
  and `SerializedGeometry.validate_consistency()` on the result); primitives
  `Cylinder`, `AnnularDisk`, `Cone`, `Sphere`; R-Z cross-section primitives
  `RzLine`, `RzRect`, `RzPolygon` with the `RzPoint` `(r, z)` type (axisymmetric
  only); serialization models `SerializedGeometry`,
  `BoundingBox`, `Vertex`, `Edge`, `Face`, `Group`, `Symmetry`, `Vec3`; STL I/O
  in `ionforge.geometry.stl_import` (`load_stl`, `mesh_stats`, `write_stl`);
  3-D rendering in `ionforge.geometry.visualization` (`render`, or
  `geo.visualize(...)`).
- `ionforge.particles`: `ParticleList` and `Particle` read and write the
  `ionforge-particles 1` text format; numpy conversion, and DataFrame
  conversion with the `pandas` extra. `ParticleListError` for a bad file.
- `ionforge.desktop`: `Engine(library, executable=None)` runs the installed
  desktop app as a windowless engine on a library folder (one process per
  folder) and exposes `projects`, `models`, `runs`, `particle_lists`. Models
  and runs carry methods (`update`, `set_params`, `set_voltage`,
  `get_geometry`, `set_geometry`, `check`, `run`, `export_file`, `wait`,
  `cancel`, `result`, `raise_for_status`, `export_result`, `export_field`,
  `export_particles`, `export_scene`). `run.result()` returns a `Result` whose
  numbers raise `UnusableResult` when its verdict is not usable. Beam builders are in
  `ionforge.desktop.beam`; the generated reply models are in
  `ionforge.desktop.types`. Standard library, pydantic and numpy only. The
  models in `ionforge/desktop/_generated.py` are generated from the vendored
  `_protocol/engine-protocol.json`: run `just engine-codegen`, or
  `just engine-vendor <file>` for a new protocol file; never edit either by
  hand. Hand-written code imports only the path-derived names
  (`RunsGetOutput`, `RunsStartInput`, ...).

## Pointers

- `README.md`: quickstart and worked snippets for every feature.
- `docs/parameters.md`: the `params` object of a desktop model (keys, units,
  allowed values).
- `docs/upgrading-to-0.10.md`: every change from 0.9 to 0.10, with the table
  of old and new names.
- `CHANGELOG.md`: changes by version.
- `examples/`: each runnable via `just example <name>`:
  - `build_geometry`: assemble a lens column from primitives.
  - `stl_round_trip`: load an STL, inspect mesh quality, re-export.
  - `json_round_trip`: serialize geometry to/from JSON.
  - `export_schema`: emit the JSON Schema for `SerializedGeometry`.
  - `visualize_geometry`: CLI viewer with `--backend`/`--color-by`.
  - `viz_matplotlib` / `viz_plotly` / `viz_pyvista`: one backend each.
- `examples/desktop/`: scripts for the desktop app (each needs the app
  installed), runnable via `just example desktop/<name>`:
  - `quickstart`: copy a template, run it and read its exported field.
  - `build_geometry`: an Einzel lens from `RzRect` rings, created and run.
  - `voltage_scan`: transmission and spot size over a list of voltages.
  - `voltage_search`: a golden-section search for the smallest spot.
  - `handle_errors`: the errors a script meets and how to handle them.
  - `two_species`: a beam of two ion species from the beam builders.
  - `particle_list_round_trip`: a particle list imported, launched and
    continued in a second run.

## Common pitfalls

- There is no top-level `ionforge` import surface. Import from
  `ionforge.geometry`, `ionforge.particles` or `ionforge.desktop`, not
  `import ionforge`.
- There is no cloud client in 0.10. `ionforge.client` and `ionforge.results`
  were removed; see `docs/upgrading-to-0.10.md`.
- Keep `ionforge.geometry` safe for Pyodide: no scipy imports.
- `Cylinder` has no end caps (it is an open lateral surface). Add `AnnularDisk`
  plates to cap the ends if a solid boundary is needed.
- Mark rotationally symmetric geometries `symmetry="axisymmetric"`. An
  axisymmetric model needs R-Z primitives (`RzRect`, `RzLine`, `RzPolygon`).
  The symmetry is on the geometry; `params["solver"]["kind"]` is `bem` or `fd`.
- `model.update(params=...)` is a patch, and a list (such as `beam.groups`)
  replaces the stored list: send every group. `model.set_params` replaces all
  of `params`.
- Copy a template with `engine.models.copy(...)` before you change or run it.
- Read numbers through the verdict: `result.summary` raises `UnusableResult`
  when the result is not usable. Do not pass `allow_unusable=True` to get a
  number for a report.
- Branch on `EngineCallError.reason` (or `matches(...)`), not on `message`.
- A script cannot read the voltages a run used. Record each voltage beside the
  run id when you start the run.
