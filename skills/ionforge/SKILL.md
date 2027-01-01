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
- The installer does not change `PATH`. Call the tool by its full path. Its help calls it `ionforge`. Do not add the app's folder to `PATH`: the solver binary in it is also named `ionforge`, and it is not this tool.
- Set `IONFORGE_LIBRARY` (or pass `--library DIR`) to a folder of your own. The tool refuses the app's own library, and a library that the app or another process has open (exit 6).

## First step, always
Run `ionforge-cli agent-guide` and `ionforge-cli help` (or `help --json`). Use `help NOUN VERB` (two words, such as `help sweep voltage`) and `schema PROCEDURE` (such as `schema models.get`) for details. They match the installed version. Trust them over this file.

## Division of work
- Geometry: build it in Python with the SDK (parametric shapes), or `model copy --template TEMPLATE_ID` a built-in template (`model list --template`), or `model import-file FILE` a `.ionforge` file that a human exported from the app.
- Run, sweep and compare with the tool: `run start --wait`, `sweep voltage`, `run get-result`, `run diff RUN_A RUN_B --select summary.spot_fwhm_gaussian_m` (each key is `[a, b, b - a]`). For a best value, sweep coarse first, then sweep fine around the best point.
- Change a voltage: `model set-voltage MODEL --electrode-name "Focus Electrode" --voltage-v -1500`. Change a stored setting: `model update MODEL --set integrator.max_time_s=2e-6`. Change a setting for one run only: `run start MODEL --set integrator.max_time_s=2e-6`.
- Sweep: `sweep voltage MODEL --electrode-name "Focus Electrode" --from -2000 --to -1000 --n-steps 5 --quantity spot_fwhm_gaussian_m --best min`.
- Hand the result to the human: `open MODEL --runs` opens the model in the app.

## Python SDK
- Package `ionforge`, module `ionforge.desktop`. Use the SDK release made for the app version: `ionforge` 0.11.0 for app 0.2.0-pre.15 or later, `pip install "ionforge==0.10.0"` for app 0.2.0-pre.12 to 0.2.0-pre.14, `pip install "ionforge==0.9.1"` for app 0.2.0-pre.11. A mismatch raises `ProtocolMismatch`, and its message says which side to update.
- `with Engine(library) as engine:` starts the engine on the library and stops it when the block ends.
- Copy a template: `engine.models.copy(template_id="tpl-einzel-lens", project_id=..., name=...)`. `engine.models.list(template=True)` lists the templates.
- An axisymmetric geometry needs R-Z shapes such as `RzRect` in `Geometry(..., symmetry="axisymmetric")`. Pass it to `engine.models.create(project_id=..., name=..., geometry=geo, params=...)`, with params copied from a template.
- Voltage: `change = model.set_voltage("Focus Electrode", -1500.0)`, then `model.run(expected_revision=change.revision).wait(timeout=600).raise_for_status()`.
- Results: `result = run.result()`. Read `result.verdict.state` and `result.warnings` first. `result.summary` raises `UnusableResult` when the verdict is not usable.
- `model.update(params=...)` is a patch. A list such as `beam.groups` replaces the stored list: send every group.
- One process per library. Run `ionforge-cli engine stop` before the SDK opens a library that the tool used, and close the SDK engine before the tool uses it.
- From 0.9: read `docs/upgrading-to-0.10.md` in the SDK repository. It lists every renamed method and key.

## Output
- When stdout is not a terminal, each command prints one JSON line: `{"schema":"ionforge.cli/2","ok":true,"command":...,"value":...}`. Read ids and numbers at `.value`. On failure, read `.error.reason` (a reason id such as `model.revision_conflict`) and `.error.message`.
- Exit codes: 0 ok, 1 internal, 2 refused, 3 not found, 4 conflict, 5 forbidden, 6 busy, 7 run failed, 8 timeout (the run goes on: `run wait RUN`), 9 cancelled, 10 version.
- `--select PATH` narrows `value` to one part, such as `--select id` or `--select 'items[0].id'`. Quote paths with `[`. When piped, the output is still the envelope: read the part with `jq -r .value`.
- `sweep voltage` prints one JSON line per point, then the envelope.

## Physics tips
- Units are SI: metres, seconds, volts. Energies are in eV, masses in u and angles in radians. Every key that has a unit ends in that unit, such as `max_time_s` or `voltage_v`.
- `transmission` is `n_transmitted / n_launched`, from 0 to 1. `spot_fwhm_gaussian_m` is the Gaussian-equivalent FWHM of the exit positions of the transmitted particles, in metres.
- Check the verdict, `transmission` and the result `warnings` before you trust a spot size. A spot size describes only the particles that reached the exit. A key is `null` when too few reach it.
- A result whose verdict is `not_usable` is not a measurement. The tool refuses its numbers (exit 4) unless you pass `--allow-unusable`, and a wait that ends with one is exit 7. Read `verdict.reasons` to find out why. A state you do not know counts as `not_usable`.
- Transmission 0 with the warning `unfinished_particles`: particles ran out of flight time. Raise `integrator.max_time_s` above the time of flight.
- If the best point of a sweep is at the end of the range, the optimum can be past it. Widen the range and sweep again.
- A run with space charge whose field does not reach its tolerance is `completed`, with the verdict `not_usable` and the reason `result.not_within_tolerance.space_charge`.
- `params.solver.kind` is `bem` or `fd`. The symmetry is on the geometry, not in `params`.
- `--electrode-name` takes the display name of the electrode (such as "Focus Electrode"), not its id. It must match exactly, case included. `model get-geometry MODEL` lists the names and voltages in `geometry.electrodes`.
- A voltage change writes this model's own geometry. Other models do not see it.
- A run cannot tell you the voltages it used. Record each voltage beside the run id.
- Run `ionforge-cli engine stop` when you are done.
