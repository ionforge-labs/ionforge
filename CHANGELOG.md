# Changelog

Earlier versions are in the [GitHub releases](https://github.com/ionforge-labs/ionforge/releases).

## Unreleased

`ionforge.desktop` speaks engine protocol 2.3. This version needs IonForge desktop 0.2.0-pre.17 or later. `ionforge` 0.11.0 is the version for IonForge desktop 0.2.0-pre.15 to 0.2.0-pre.16.

### Breaking changes

- **Protocol 2.3.** An app that speaks protocol 2.2 or lower raises `ProtocolMismatch`. Its message says which app or SDK version to install.

### New

- The `mesh` of a `models.check` reply has `fitted`: `True` when the app fitted the 3D mesh to its panel limit. `mesh.message` then holds the app's warning. Read it from the `MeshStatus` type.

## 0.11.0

`ionforge.desktop` speaks engine protocol 2.2. This version needs IonForge desktop 0.2.0-pre.15 or later. `ionforge` 0.10.0 is the version for IonForge desktop 0.2.0-pre.12 to 0.2.0-pre.14.

### Breaking changes

- **Protocol 2.2.** An app that speaks protocol 2.0 or 2.1 raises `ProtocolMismatch`. Its message says which app or SDK version to install.

### New

- `models.check` replies have `field_inputs` and `live`, and the cost text has `confirm_limits`. Read them from the `ModelsCheckOutput` type.
- The protocol has the procedure `licence.get`. The SDK has no method for it yet.

## 0.10.0

`ionforge.desktop` speaks engine protocol 2. This version needs IonForge desktop 0.2.0-pre.12 or later. `ionforge` 0.9.1 is the last version for IonForge desktop 0.2.0-pre.11. Python 3.11 or later.

Read [Upgrading to ionforge 0.10](docs/upgrading-to-0.10.md) before you update a script. It has the full table of old and new names.

### Breaking changes

- **Protocol 2.** The SDK works with an app of protocol major 2 and a protocol minor at or above its own. `ProtocolMismatch` says which side to update. The SDK no longer compares the SHA-256 of the protocol file.
- **The cloud API client is removed.** `ionforge.client`, `ionforge.results`, the private `ionforge._types`, the `client` extra (`httpx`) and `examples/run_simulation.py` are gone. `ionforge.geometry`, `ionforge.particles` and `ionforge.desktop` remain. The geometry JSON format did not change.
- **SI names and radians.** Every key that has a unit ends in that unit (`_m`, `_s`, `_v`, `_ev`, `_rad`, ...). Mass is `mass_u`. The beam builder arguments follow: `Species(mass_u=)`, `Frame(origin_m=)`, `Disk(radius_m=)`, `UniformCone(half_angle_rad=)`, `GaussianDirection.from_fwhm_rad()`, `FixedTime(value_s=)`, `GaussianEnergy(center_ev=)`, `Group(color=)`, `ParticleListSource(particle_list=)` and others. A cone half angle is now in radians: convert old degree values.
- **One geometry per model.** `engine.geometries` is gone. Use `models.create(geometry=...)`, `model.get_geometry()`, `model.set_geometry(...)`, `model.set_voltage(electrode_name, voltage_v)` and `models.import_geometry(...)`.
- **`update` is a patch.** `models.update(params=...)` changes only the keys you send. `models.set_params` replaces all of `params` and needs `expected_revision`. `description=None` and `note=None` now clear the value.
- **Solver settings.** `params["solver"]["kind"]` is `"bem"` or `"fd"`. The symmetry is on the geometry. Fast Adjust is gone: use `solver.unit_fields`.
- **Renamed methods.** `models.clone` is `models.copy`. `models.list_templates()` is `models.list(template=True)`. `models.export` is `export_file`, with `include=["runs", "field"]`; by default it exports the model only. `models.import_from` is `models.import_file`. `models.runs(id).create(...)` is `runs.start(model_id, ...)`, and `models.runs(id).list()` is `runs.list(model_id=...)`. `runs.results(id).list()` is `runs.get_result(id)`. `runs.result_files` is `runs.list_files`. `run.export_result_file("result" | "field", path)` is `run.export_result(path)` and `run.export_field(path)`. `runs.set_note` is `runs.update(note=...)`. The particle export kind `"transmitted"` is `"exit"`.
- **Errors.** `EngineCallError` has `procedure`, `code`, `reason`, `message`, `hint`, `path`, `data` and `also`, and `matches(reason)`. `path` is now the input key at fault; the procedure is `procedure`. `status` is gone. `BadRequestError` is `InvalidError` and `InternalServerError` is `InternalError`. `ProtocolError.path` is `ProtocolError.procedure`.
- **Results have a verdict.** `run.result()` and `runs.get_result(run_id)` return a `Result`. Its `verdict` and `warnings` can always be read. Its numbers raise `UnusableResult` when the verdict state is not `usable` or `usable_with_warnings`, unless you pass `allow_unusable=True`. The same rule applies to `n_launched` and `n_transmitted` of a `runs.list` entry and to the run exports.
- **Run records.** `seq` is `number`, `completed_at` is `ended_at`, and `error_code` and `error_message` are the object `error`. The statuses `not_within_tolerance` and `interrupted` are gone.
- **Result keys.** `spot_fwhm_m` is `spot_fwhm_gaussian_m` and `exit_energy_fwhm_ev` is `exit_energy_fwhm_gaussian_ev`, with the same numbers. Other summary and histogram keys follow protocol 2.

### New

- `engine.supports(procedure)`, `engine.info.capabilities`, `engine.info.protocol_minor` and `engine.get_protocol()`.
- `models.check`, `models.copy_run_inputs`, `models.set_params`, `models.set_voltage`, `models.export_scene` and `runs.export_scene`.
- `expected_revision` on `runs.start` and `models.check`. `reproduce_run_id` on `runs.start`.
- `ResultNotRequested`, `ResultDeleted` and `ResultMissing` for a completed run with no result.
- Model notices: a `removed_setting` notice stops a run until you dismiss it with `model.update(notices=[])`.
- Unit constants `mm`, `um`, `deg` and `mrad` in `ionforge.desktop`.
- `particle_lists.list` returns a `Page`, and `particle_lists.list_autopaginate` reads every page.
