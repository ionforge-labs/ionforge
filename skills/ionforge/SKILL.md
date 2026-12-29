---
name: ionforge
description: Use the IonForge command line tool and Python SDK to build, run, sweep and compare charged particle optics simulations. Use it when a task asks to simulate, tune or compare ion or electron optics (lenses, electrodes, voltages, beams) with the IonForge desktop app installed.
---

# IonForge from an agent

## When to use
- The task needs a simulation of a charged particle beam in electrodes: transmission, spot size, a voltage sweep or a comparison of runs.
- The IonForge desktop app is installed on this machine.

## Find the tool
- macOS: `/Applications/IonForge.app/Contents/MacOS/ionforge-cli`
- Windows: `%LOCALAPPDATA%\IonForge\ionforge-cli.exe`
- The installer does not change `PATH`. Call the tool by its full path. Its help calls it `ionforge`.
- Set `IONFORGE_LIBRARY` (or pass `--library DIR`) to a folder of your own. The tool refuses the app's own library, and a library that the app or another process has open.

## First step, always
Run `ionforge-cli agent-guide` and `ionforge-cli help` (or `help --json`). Use `help NOUN VERB` (two words, such as `help sweep voltage`) and `schema PROCEDURE` for details. They match the installed version. Trust them over this file.

## Division of work
- Geometry: build it in Python with the SDK (parametric shapes), or `model clone` a template (`template list`), or `model import FILE --project P` a `.ionforge` file that a human exported from the app.
- Run, sweep and compare with the tool: `run start --wait`, `sweep voltage`, `result get`, `run diff RUN_A RUN_B --select summary.spot_fwhm_m` (each key is `[a, b, b - a]`). For a best value, sweep coarse first, then sweep fine around the best point.
- Hand the result to the human: `open MODEL --runs` opens the model in the app.

## Python SDK
- Package `ionforge`, module `ionforge.desktop`. Use the SDK release made for the app version (for app 0.2.0-pre.11: `pip install "ionforge==0.9.0"`). A mismatch raises `ProtocolMismatch`.
- `with Engine(library) as engine:` starts the engine on the library and stops it when the block ends.
- An axisymmetric geometry needs R-Z shapes such as `RzRect` in `Geometry(..., symmetry="axisymmetric")`. Create it with `engine.geometries.create(project_id=..., name=..., geometry_data=geo)`, then `engine.models.create(...)` with params copied from a template.
- One process per library. Run `host stop` before the SDK opens a library that the tool used, and close the SDK engine before the tool uses it.

## Output
- When stdout is not a terminal, each command prints one JSON line: `{"schema":"ionforge.cli/1","ok":true,"command":...,"value":...}`. Read ids and numbers at `.value`. On failure, read `.error.message`.
- Exit codes: 0 ok, 1 internal, 2 refused, 3 not found, 4 conflict, 5 forbidden, 6 busy, 7 run failed, 8 timeout (the run goes on: `run wait RUN`), 9 cancelled, 10 version.
- `--select PATH` narrows `value` to one part, such as `--select id` or `--select 'items[0].id'`. Quote paths with `[`. When piped, the output is still the envelope: read the part with `jq -r .value`.
- `sweep voltage` prints one JSON line per point, then the envelope.

## Physics tips
- Units are SI: metres, seconds, volts. Energies are in eV and masses in atomic mass units.
- `transmission` is `n_transmitted / n_launched`, from 0 to 1. `spot_fwhm_m` is the Gaussian-equivalent FWHM of the exit positions of the transmitted particles, in metres.
- Check `transmission` and the result `warnings` before you trust a spot size. A spot size describes only the particles that reached the exit. A key is `null` when too few reach it.
- Transmission 0 with the warning `unfinished_particles`: particles ran out of flight time. Raise `integrator.t_max`.
- If the best point of a sweep is at the end of the range, the optimum can be past it. Widen the range and sweep again.
- A run with space charge can end `not_within_tolerance`: its space-charge field did not reach the requested tolerance. The tool exits 7 and the SDK raises `RunFailed`. The result is kept, with `spaceCharge` `{"status": "not_within_tolerance", "reason": ...}` in `result get`; its numbers are not those of a converged field. Check `spaceCharge` before you use a result.
- The field grid has a fixed default size (`solver.resolution.nr` and `.nz`; 101 x 201 for axisymmetric models). It does not adapt to the geometry. If a plate, gap or hole is smaller than a few cells, raise the resolution and check that the exit energy agrees with the electrode voltages. Set `solver.solver_type` in the same command as a `solver.resolution` value, or set the whole `solver` object.
- An ideal grid (a mesh that sets the potential and lets particles through) is a geometry group with a voltage and `"transparent": true`. It must be a zero-width line along R or Z, and the solver must be `fd_axisym` or `fd_2d`.
- `--group` takes the display name of the electrode group (such as "Focus Electrode"), not its id. It must match exactly, case included. `geometry get GEOMETRY_ID` lists the names.
- A voltage change writes the geometry, so every model that shares that geometry sees it.
- Run `host stop` when you are done.
