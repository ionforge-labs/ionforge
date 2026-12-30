# Upgrading to ionforge 0.10

This page is for a user of `ionforge` 0.9 who has scripts for the IonForge desktop app. It says what changed in 0.10.0 and what to change in a script.

## Requirements

- `ionforge` 0.10.0 speaks engine protocol 2. It needs IonForge desktop 0.2.0-pre.12 or later.
- `ionforge` 0.9.1 is the last version for IonForge desktop 0.2.0-pre.11. Install it with `pip install "ionforge==0.9.1"` if you keep that app version.
- Python 3.11 or later.
- At start, the SDK reads the engine's `engine.hello`. The engine must speak protocol major 2, with a protocol minor at or above the SDK's. Otherwise `Engine(...)` raises `ProtocolMismatch`, and the message says which side to update: the app or the SDK.
- A later minor of the protocol only adds things: a procedure, an optional input key, a reply key or an enum value. Before you call a procedure that a later minor added, check `engine.supports("<procedure>")`. `engine.info.capabilities` lists every procedure the engine answers for a script. `engine.info.protocol_minor` is the engine's minor. `engine.get_protocol()` returns the engine's whole protocol file.
- The SDK no longer compares the SHA-256 of the protocol file. `engine.info.protocol_sha256` is for bug reports.

## What to change first

1. Replace each removed or renamed name. The [table](#09-to-010) lists every change of the public Python API.
2. Write every value in SI, with the key names of protocol 2. Every key that has a unit ends in that unit. A cone half angle changes its number: degrees become radians (see [Units](#units)).
3. Check each `models.update(params=...)` and `model.update(params=...)`. In 0.9 it replaced all of `params`. Now it is a patch (see [Models and geometry](#models-and-geometry)).
4. Read results through the verdict (see [Results and the verdict](#results-and-the-verdict)).
5. Catch the new exception names, and read `reason` (see [Errors](#errors)).

An old key is refused before anything is sent. The SDK raises a pydantic `ValidationError` (a `ValueError`) that names the key, such as `params.integrator.t_max` with `Extra inputs are not permitted`. Only a raw `engine.call` reaches the engine with the key: the engine then refuses it with an `InvalidError` with the reason `input.unknown_key`.

## 0.9 to 0.10

"(removed)" means that nothing replaces the name. "(new)" means that 0.9 had nothing for the job.

### Engine and protocol

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `SUPPORTED_PROTOCOLS == (1,)` | `SUPPORTED_PROTOCOLS == (2,)` | |
| `EngineInfo(protocol, protocol_sha256, app_version, solver)` | `EngineInfo(protocol, protocol_minor, capabilities, protocol_sha256, app_version, solver)` | `capabilities` is a `frozenset` of procedure names. |
| (new) | `engine.supports(procedure)` | `True` when the engine answers the procedure for a script. |
| (new) | `engine.get_protocol()` | The engine's protocol file, as a `dict`. |
| `engine.geometries` | (removed) | A geometry belongs to one model. See [Models and geometry](#models-and-geometry). |
| `ProtocolMismatch(..., engine_sha256=, sdk_sha256=)` | `ProtocolMismatch(..., minor=, required_minor=)` | No SHA-256 check. New attributes `protocol_minor` and `required_minor`. |
| `ProtocolError.path` | `ProtocolError.procedure` | The procedure of the call. `reason` is unchanged. |
| `EngineEvent.name == "run://updated"`, payload `runId` | `EngineEvent.name == "run.updated"`, payload `run_id` | Every event name and payload key follows protocol 2. |
| `engine.call(path, input)` | `engine.call(path, input)` | Unchanged. It sends the input unchecked and does not check a verdict. |

### Projects

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `projects.create(name=, description=)` | `projects.create(name=, description=, client_request_id=)` | By default the SDK makes a new `client_request_id` for each call. |
| `projects.update(id, description=None)` left the description unchanged | `projects.update(id, description=None)` clears it | Leave `description` out to keep it. |
| `projects.list_autopaginate(search=, page_size=)` | `projects.list_autopaginate(search=, page_size=, offset=)` | Every `list_autopaginate` takes `offset`. |
| `project.geometry_count`, `project.model_count` (`projects.get`) | `project.n_models` | |
| `Page(items, total)` | `Page(items, total, next_offset)` | `next_offset` is `None` on the last page. |

### Models

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `models.clone(template_id=, project_id=, name=)` | `models.copy(template_id=, project_id=, name=)` | The copy gets its own copy of the template's geometry. |
| `models.list_templates()` | `models.list(template=True)`, `models.list_autopaginate(template=True)` | Returns a `Page`, not a list. |
| `models.list(simulator_type=)` | (removed) | |
| `models.create(simulator_type=, geometry_id=, params=)` | `models.create(geometry=, params=, client_request_id=)` | `geometry` is a `Geometry`, a `SerializedGeometry` or the engine's geometry mapping. |
| `models.update(id, geometry_id=)`, `model.update(geometry_id=)` | (removed) | Use `models.set_geometry`. |
| `models.update(id, params=)` replaced all of `params` | `models.update(id, params=)` is a patch | The engine changes only the keys you send. |
| (new) | `models.set_params(id, params=, expected_revision=)`, `model.set_params(params)` | Replaces all of `params`. `expected_revision` is required. |
| `models.update(id, description=None)` left the description unchanged | `models.update(id, description=None)` clears it | Leave `description` out to keep it. |
| (new) | `models.update(id, notices=, preview=)`, `model.update(notices=)` | `notices=[]` dismisses every notice. |
| `model.set_voltage(group, voltage, force=)` | `model.set_voltage(electrode_name, voltage_v, electrode_id=, force=)` | Returns `ModelsSetVoltageOutput`: the model's new `revision` and `electrodes_without_voltage`. It also sets `model.revision` to the new revision. |
| (new) | `models.set_voltage(id, voltage_v=, electrode_name=, electrode_id=, expected_revision=)` | |
| `engine.geometries.get(id)` | `models.get_geometry(id)`, `model.get_geometry()` | The reply has `geometry` and the model's `revision`. |
| `engine.geometries.update(id, geometry_data=)` | `models.set_geometry(id, geometry=, expected_revision=, params=)`, `model.set_geometry(geometry, params=)` | `expected_revision` is required. |
| `engine.geometries.create(project_id=, name=, geometry_data=)` | `models.create(geometry=)` or `models.set_geometry(...)` | |
| `engine.geometries.list()`, `.list_autopaginate()`, `.delete(id)` | (removed) | List or delete the model. |
| (new) | `models.import_geometry(id, path, expected_revision=)` | Reads a geometry file into a model. |
| (new) | `models.export_scene(id, path, ...)`, `model.export_scene(path, ...)` | A `.glb` 3D scene of the geometry. `sweep_rad` is in radians. |
| (new) | `models.check(id, kind=, parent_run_id=, params=, draft=, expected_revision=)`, `model.check(...)` | Says whether a run would start, without starting it. |
| (new) | `models.copy_run_inputs(id, run_id, expected_revision=)` | Copies a run's `params` and electrode voltages onto its model. |
| `models.export(model_id, path, include_runs=True, include_fields=False)`, `model.export(path, ...)` | `models.export_file(model_id, path, include=)`, `model.export_file(path, include=)` | `include` is a list of `"runs"` and `"field"`. By default the file holds the model and its geometry only. In 0.9 the default included the runs. |
| `models.import_from(path, project_id=)` returned the model | `models.import_file(path, project_id=)` returns the receipt | `imported.model_id`, `imported.name`, `imported.n_runs`. `engine.import_model(path, project_id=)` still returns the model. |
| `models.runs(model_id).create(params=, kind=, parent_run_id=)` | `runs.start(model_id, params=, kind=, parent_run_id=, reproduce_run_id=, expected_revision=, client_request_id=)` | `model.run(...)` takes the same keyword arguments. |
| `models.runs(model_id).list(status=)`, `.list_autopaginate(status=)` | `runs.list(model_id=, statuses=)`, `runs.list_autopaginate(model_id=, statuses=)` | `statuses` is a list. |
| `ModelRuns` | (removed) | |
| `model.is_template` | `model.template` | |
| `model.run_count` (`models.get`) | `model.n_runs` | |
| `model.geometry_id`, `model.geometry_revision`, `model.simulator_type` | (removed) | One `revision` per model. It changes with a voltage, an electrode or the mesh too. |
| (new) | `model.symmetry`, `model.notices`, `model.preview`, `model.latest_run_verdict_state` | `latest_run_verdict_state` is on `models.get` only. |

### Runs

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| (new) | `runs.start(model_id, ...)` | `expected_revision` starts no run when the model has another revision. `reproduce_run_id` replays the inputs of an earlier run; send it alone. |
| `runs.list(status=)` | `runs.list(statuses=)` | Also `model_id=` and `allow_unusable=`. |
| `runs.results(run_id).list()` | `runs.get_result(run_id, allow_unusable=)` | Returns one `Result`, not a page. |
| `RunResults` | (removed) | |
| `run.result()` returned the raw result record | `run.result(allow_unusable=)` returns a `Result` | See [Results and the verdict](#results-and-the-verdict). |
| `runs.result_files(id)`, `run.result_files()` | `runs.list_files(id)`, `run.list_files()` | |
| `runs.export_result_file(id, "result", path)`, `run.export_result_file("result", path)` | `runs.export_result(id, path)`, `run.export_result(path)` | |
| `runs.export_result_file(id, "field", path)`, `run.export_result_file("field", path)` | `runs.export_field(id, path)`, `run.export_field(path)` | |
| `export_particles(path, "transmitted")` | `export_particles(path, "exit")` | `"final"` and `"continuation"` are unchanged. |
| (new) | `allow_unusable=` on `export_result`, `export_field`, `export_particles`, `export_scene` | By default the SDK refuses to export a result whose verdict is not usable. |
| (new) | `runs.export_scene(id, path, ...)`, `run.export_scene(path, ...)` | A `.glb` 3D scene of the run. `sweep_rad` is in radians. |
| `runs.set_note(id, note)` | `runs.update(id, note=)`, `run.update(note=)` | `note=None` clears the note. Leave `note` out to keep it. |
| `runs.delete_files(id)` | `runs.delete_files(id, include_inputs=)`, `run.delete_files(include_inputs=)` | `include_inputs=True` also deletes the recorded inputs: the run can then not be reproduced. |
| `run.seq` | `run.number` | |
| `run.completed_at` | `run.ended_at` | |
| `run.error_code`, `run.error_message` | `run.error` | One error object: `code`, `reason`, `message`, `hint`, `path`, `data`, `also`. |
| `run.geometry_id`, `run.simulator_type` | (removed) | `run.unit_fields` says whether the run solved one field per electrode. |
| Status `not_within_tolerance` | Status `completed`, verdict `not_usable` | |
| Status `interrupted` | Status `failed`, `run.error.reason == "run.failed.interrupted"` | |
| `RunListItem` (list entry) | `RunListEntry` | |
| `entry.transmission` (list entry) | `entry.n_launched`, `entry.n_transmitted`, `entry.verdict_state` | The two counts raise `UnusableResult` when `verdict_state` is not usable, unless the list was read with `allow_unusable=True`. |
| (new) | `run.verdict`, `run.result_state` (`runs.get`) | `result_state` is `available`, `not_requested`, `deleted` or `missing`. |
| (new) | `run.reproduce_run_id`, `run.reproduction`, `run.solver`, `run.limits` | |
| `RunFailed(run_id, status, error_message)` | `RunFailed(run_id, status, error)` | New attributes `error` and `reason`. `error_message` is still there. |

### Results

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| (new) | `Result` | `verdict` and `warnings` can always be read. The numbers raise `UnusableResult` unless the verdict is usable. |
| (new) | `USABLE_STATES` | `{"usable", "usable_with_warnings"}`. |
| `result.space_charge` | `result.verdict` | A space-charge field that is not within tolerance gives `not_usable` with the reason `result.not_within_tolerance.space_charge`. |
| `result.transmission` (the transmission rule) | `result.detector` | The transmitted fraction is `result.summary.transmission`. |
| `result.termination_stats` | `result.termination_counts` | |
| `result.file_size` | `result.size_bytes` | |
| `result.solver_meta` | `result.solver_metadata` | |
| (new) | `result.quantities`, `result.particle_ends`, `result.layout` | |
| `summary.spot_fwhm_m` | `summary.spot_fwhm_gaussian_m` | The number is the same: 2.3548200450309493 times the standard deviation. |
| `summary.exit_energy_fwhm_ev` | `summary.exit_energy_fwhm_gaussian_ev` | The number is the same. |
| `summary.elapsed_mean_s`, `summary.elapsed_std_s` | `summary.tof_mean_s`, `summary.tof_std_s` | |
| `summary.arrival_mean_s`, `summary.arrival_std_s` | `summary.arrival_time_mean_s`, `summary.arrival_time_std_s` | |
| `summary.termination_by_reason` | `summary.n_particles_by_termination` | |
| `summary.domain` | `summary.symmetry` | |
| `distributions.input_energies_ev` | `distributions.source_energy_ev` | |
| `distributions.exit_energies_ev`, `exit_positions_m`, `exit_radii_m` | `distributions.exit_energy_ev`, `exit_position_m`, `exit_radius_m` | |
| `distributions.exit_elapsed_s`, `exit_times_s` | `distributions.exit_tof_s`, `exit_arrival_time_s` | |

### Particle lists

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `particle_lists.list()` returned a list | `particle_lists.list(limit=, offset=)` returns a `Page` | |
| (new) | `particle_lists.list_autopaginate(page_size=, offset=)` | |
| `particle_lists.import_file(...).list` | `particle_lists.import_file(...).particle_list` | `created` is unchanged. |
| `entry.byte_size` | `entry.size_bytes` | |

The species mapping of `particle_lists.import_file` keeps the key `mass_amu`, and so do the columns of a particle list file. The number is in u.

### Exceptions

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `BadRequestError` | `InvalidError` | Code `invalid`. |
| `InternalServerError` | `InternalError` | Code `internal`. |
| `NotFoundError`, `ConflictError`, `ForbiddenError` | Unchanged names | Codes `not_found`, `conflict`, `forbidden`. |
| `EngineCallError.code` (`"BAD_REQUEST"`, ...) | `EngineCallError.code` (`"invalid"`, ...) | Lower-case words. |
| `EngineCallError.status` | (removed) | An error has no status number. |
| `EngineCallError.path` (the procedure) | `EngineCallError.procedure` | |
| (new) | `EngineCallError.path` | The input key the error is about, or `None`. |
| (new) | `EngineCallError.reason`, `.hint`, `.also` | `message` and `data` are unchanged. |
| (new) | `EngineCallError.matches(reason)` | Matches by whole dot segment. |
| `RevisionConflict` | `RevisionConflict` | Reason `model.revision_conflict`. It covers the model's geometry too. |
| (new) | `ResultNotRequested`, `ResultDeleted`, `ResultMissing` | `ConflictError` subclasses for a completed run with no result. |
| (new) | `UnusableResult` | The numbers of a result were read, and its verdict does not allow it. |

### Beam builders (`ionforge.desktop.beam`)

| 0.9 | 0.10 | Note |
| --- | --- | --- |
| `Species(mass_amu=)` | `Species(mass_u=)` | The number is the same: u. |
| `Frame(origin=)` | `Frame(origin_m=)` | |
| `Disk(radius=, inner_radius=)` | `Disk(radius_m=, inner_radius_m=)` | |
| `Line(half_extent_uvw=)` | `Line(half_extent_m=)` | |
| `Rectangle(half_width_u=, half_width_v=)` | `Rectangle(half_width_u_m=, half_width_v_m=)` | |
| `GaussianPosition(sigma_u=, sigma_v=, sigma_w=)` | `GaussianPosition(std_u_m=, std_v_m=, std_w_m=)` | |
| `GaussianDirection(sigma_slope=)` | `GaussianDirection(slope_std=)` | No unit: the standard deviation of the slope. |
| `GaussianDirection.from_fwhm_deg(fwhm_deg)` | `GaussianDirection.from_fwhm_rad(fwhm_rad)` | Radians. `from_fwhm_deg(2.0)` becomes `from_fwhm_rad(2.0 * deg)`. |
| `UniformCone(half_angle_deg=)` | `UniformCone(half_angle_rad=)` | Radians, 0 to pi/2. `half_angle_deg=2` becomes `half_angle_rad=2 * deg`. |
| `TwissPlane(emittance_rms=)` | `TwissPlane(emittance_rms_m_rad=)` | |
| `TwissPlane.from_edge(emittance_edge=)` | `TwissPlane.from_edge(emittance_edge_m_rad=)` | |
| `TwissPlane.from_normalised(emittance_normalised_rms=)` | `TwissPlane.from_normalised(emittance_normalised_rms_m_rad=)` | The method keeps its name. |
| `GaussianEnergy(centre_ev=)` | `GaussianEnergy(center_ev=)` | |
| `FixedTime(t_s=)` | `FixedTime(value_s=)` | |
| `GaussianTime(centre_s=)` | `GaussianTime(center_s=)` | |
| `Group(colour=)`, `GroupColour` | `Group(color=)`, `GroupColor` | The seven values are unchanged. |
| `ParticleListSource(asset=)` | `ParticleListSource(particle_list=)` | |
| `ray_fan(origin=, half_angle_deg=, mass_amu=, t_s=)` | `ray_fan(origin_m=, half_angle_rad=, mass_u=, value_s=)` | `half_angle_rad` is in radians. |
| `beta_gamma(energy_ev, mass_amu)`, `speed_from_energy(energy_ev, mass_amu)` | `beta_gamma(energy_ev, mass_u)`, `speed_from_energy(energy_ev, mass_u)` | |

`Beam.from_model` and `Beam.from_wire` read the protocol 2 keys.

### Params keys (`params` of a model or a run)

| 0.9 | 0.10 |
| --- | --- |
| `solver.solver_type` (`bem_axisym`, `fd_axisym`, `fd_2d`, `bem_3d`) | `solver.kind` (`bem` or `fd`); the symmetry is on the geometry |
| `solver.resolution.nr`, `nz`, `nx`, `ny` | `solver.resolution.n_points_r`, `n_points_z`, `n_points_x`, `n_points_y` |
| `solver.resolution.max_iter`, `rtol`, `z_max` | `solver.resolution.max_iterations`, `relative_tolerance`, `z_max_m` |
| `fast_adjust`, `live_tuning.enabled` | `solver.unit_fields` |
| `symmetry`, `symmetry.mirrorMode` | (removed) |
| `integrator.t_max` | `integrator.max_time_s` |
| `integrator.dt_init`, `dt_min`, `dt_max` | `integrator.initial_step_s`, `min_step_s`, `max_step_s` |
| `integrator.rtol`, `atol`, `store_every` | `integrator.relative_tolerance`, `absolute_tolerance`, `trajectory_step_interval` |
| `ensemble.store_trajectories` | `integrator.store_trajectories` |
| `ensemble`, `target` | `detector` |
| `ensemble.detector_plane_z` | `detector.plane_position_m` |
| `ensemble.slit_centre`, `ensemble.slit_half_width` | `detector.slit_center_m`, `detector.slit_half_width_m` |
| `ensemble.reference_ray` (`mode`, `group_id`, `origin`) | `reference_ray` (`kind`, `beam_group_id`, `origin_m`) |
| `spaceCharge` (`model.max_iter`, `tol`, `field_rays`) | `space_charge` (`model.max_passes`, `relative_tolerance`, `n_field_particles`) |
| `magneticField` (`coils[].type`, `centre`, `radius`, `length`, `spacing`) | `magnetic_field` (`coils[].kind`, `center_m`, `radius_m`, `length_m`, `spacing_m`) |
| `callbacks.drag.drag_coeff` | `drag.coefficient_kg_per_s` |
| `callbacks.rf_drives[]` (`group_id`, `freq_hz`) | `rf_drives[]` (`electrode_id`, `frequency_hz`) |
| `callbacks.radial_aperture` (`r_max`, `z_min`, `z_max`) | `radial_aperture` (`r_max_m`, `z_min_m`, `z_max_m`) |
| `unit_fields.voltages` | (removed: a script cannot read the voltages a run used) |

The beam keys follow the builder arguments above. [`parameters.md`](parameters.md) is the reference of every `params` key in protocol 2.

### Generated types (`ionforge.desktop.types`)

The generated models follow the procedures of protocol 2. The models of removed procedures are gone: `Geometries*`, `ModelsClone*`, `ModelsListTemplates*`, `ModelsRuns*`, `ResultsList*`, `RunsExportResultFile*`, `RunsResultFiles*` and `RunsSetNote*`. The models of removed settings and records are gone too: `CallbackParams`, `EnsembleParams`, `TargetParams`, `TargetType`, `LiveTuningParams`, `SymmetryParams`, `MirrorMode`, `UnitFieldsParams`, `RetiredSpaceChargeParams`, `SimulatorType`, `SolverType`, `Geometry`, `GeometryWithData`, `RunListItem`, `RunTransmission`, `ResultDomain`, `SpaceChargeSection`, `SpaceChargeStatus`, `SpaceChargeMark`, `ErrorCode` and the `ErrorData*` models, among others. Run `dir(ionforge.desktop.types)` for the full list of 0.10. Each new procedure has its models, such as `RunsGetResultItem`, `ModelsCheckOutput` and `ModelsSetVoltageOutput`. Every field name is snake_case, as in the protocol.

### Modules

| 0.9 | 0.10 |
| --- | --- |
| `ionforge.client` (`IonForge`, `AsyncIonForge`) | (removed) |
| `ionforge.results` (`load_result`, `RunResultData`) | (removed) |
| `ionforge._types` | (removed) |
| The `client` extra (`httpx`) | (removed) |
| (new) | `ionforge.desktop.units` (`mm`, `um`, `deg`, `mrad`), also importable from `ionforge.desktop` |
| `ionforge.geometry`, `ionforge.particles` | Unchanged |

## Units

Every value that the SDK sends or reads is SI. Angles are in radians. A key that has a unit ends in that unit: `_m`, `_s`, `_v`, `_ev`, `_a`, `_a_per_m`, `_hz`, `_rad`, `_kg_per_s`, `_m_rad`. Mass is in u (`mass_u`). Charge is in elementary charges (`charge_number`). The SDK converts no value.

Only the angles change their number. A length that gained `_m` keeps its number: every length was in metres before. A time step keeps its number. A mass keeps its number: `mass_amu` and `mass_u` are both in u.

| Value | 0.9 | 0.10 |
| --- | --- | --- |
| Cone half angle | `half_angle_deg`, degrees | `half_angle_rad`, radians |
| Gaussian direction from a FWHM | `from_fwhm_deg(2.0)` | `from_fwhm_rad(2.0 * deg)` |
| Ray fan half angle | `half_angle_deg` | `half_angle_rad` |
| Sweep angle of a 3D scene | (new) | `sweep_rad`, radians |
| Field solve time | (new) | `run.field_solve_time_s` (`runs.get`), seconds |

The constants `mm`, `um`, `deg` and `mrad` make a value readable. Multiply to write a value. Divide to read one:

```python
from ionforge.desktop import deg, mm, mrad, um
from ionforge.desktop.beam import Disk, GaussianDirection, UniformCone

aperture = Disk(radius_m=0.5 * mm)
cone = UniformCone(half_angle_rad=2 * deg)
spread = GaussianDirection.from_fwhm_rad(5 * mrad)
print(aperture.radius_m / mm)  # 0.5
print(f"{aperture.radius_m / um:.1f} um")  # 500.0 um
```

## Errors

The engine answers an error with one error object. `EngineCallError` and its subclasses have its keys as attributes:

| Attribute | Meaning |
| --- | --- |
| `procedure` | The procedure that was called, such as `runs.start`. |
| `code` | `invalid`, `not_found`, `conflict`, `forbidden` or `internal`. |
| `reason` | The reason id: dotted words, such as `model.revision_conflict`. Branch on it. |
| `message` | Text for a person. It can change in any release. |
| `hint` | Text that says what to do, or `None`. |
| `path` | The input key the error is about, such as `expected_revision`, or `None`. |
| `data` | The facts of this reason, such as `nearest` for `input.unknown_key`. Empty when the reason has none. |
| `also` | The other faults of the same call, each with the keys above. |

The SDK raises one class for each code: `InvalidError`, `NotFoundError`, `ConflictError`, `ForbiddenError` and `InternalError`. Some reasons have a subclass of their own: `RevisionConflict`, `ResultNotRequested`, `ResultDeleted` and `ResultMissing`, all `ConflictError`. `matches(reason)` compares by whole dot segment: `run.wrong_state` matches `run.wrong_state.files_deleted` and does not match `run.wrong`.

```python
from ionforge.desktop import ConflictError, InvalidError


def start(model):
    try:
        return model.run(expected_revision=model.revision)
    except InvalidError as exc:
        if exc.matches("model.check_failed"):
            print("the model cannot run:", exc.reason, exc.message)
        raise
    except ConflictError as exc:
        if exc.matches("model.revision_conflict"):
            print("the model changed since it was read: read it again")
        raise
```

A failed run gives its error in `run.error`, with the same keys. `run.raise_for_status()` raises `RunFailed`, with the run's `error` and its `reason`.

Input that does not fit the protocol raises a pydantic `ValidationError` before anything is sent. It is a `ValueError`.

## Results and the verdict

A run status says how a run ended. Whether its numbers can be used is the verdict of its result. The engine decides the verdict.

- `run.result()` and `engine.runs.get_result(run_id)` return a `Result`.
- `result.verdict` (`state` and `reasons`) and `result.warnings` can always be read.
- `state` is `usable`, `usable_with_warnings` or `not_usable`. A state that the SDK does not know counts as not usable.
- The numbers (`summary`, `distributions`, `quantities`, `termination_counts`, `particle_ends` and the rest) raise `UnusableResult` when the state is not `usable` or `usable_with_warnings`.
- To read the numbers of such a result for inspection, pass `allow_unusable=True`. They are not a measurement.
- The same rule applies to `n_launched` and `n_transmitted` of a `runs.list` entry, and to `export_result`, `export_field`, `export_particles` and `export_scene` of a run.
- A completed run can have a `not_usable` result. For example, a space-charge run that does not reach its tolerance is `completed`, with the reason `result.not_within_tolerance.space_charge`.
- A completed run with no result raises `ResultNotRequested` (a `field_only` run), `ResultDeleted` or `ResultMissing`.
- After `runs.delete_files`, the summary, the distributions and the verdict can still be read. Exports are refused.

```python
from ionforge.desktop import UnusableResult


def report(run):
    result = run.wait(timeout=600).raise_for_status().result()
    print(result.verdict.state, [w.reason for w in result.warnings])
    try:
        print("transmission:", result.summary.transmission)
    except UnusableResult as exc:
        print("not a measurement:", exc.state, exc.reasons)
```

`engine.call("runs.get_result", ...)` returns the raw reply and checks no verdict. A script that reads results this way must check `verdict.state` itself.

## Models and geometry

- **A geometry belongs to one model.** There is no `engine.geometries`. Give the geometry to `models.create(geometry=...)`, read it with `model.get_geometry()`, replace it with `model.set_geometry(geometry)` and read a file with `models.import_geometry`. A model made with `models.copy` has its own geometry. The geometry JSON format of `ionforge.geometry` did not change: the SDK writes it in the engine's form when it sends it.
- **Voltages are in the geometry.** `model.set_voltage(electrode_name, voltage_v)` changes this model only. `model.get_geometry().geometry.electrodes` gives each electrode with its `voltage_v`, as the model has it now.
- **A script cannot read the voltages a run used.** A script also cannot read the run log or the record of what changed in each run. To keep the voltage of each run of a scan, record it beside the run id when you start the run.
- **`update` is a patch.** `model.update(params=...)` changes only the keys you send. An object merges key by key. A list, such as `beam.groups`, replaces the stored list. `None` clears a key, sets it back to its default, or is refused: the `patches` section of the protocol file (`engine.get_protocol()["patches"]`) gives the rule for each key. To replace all of `params`, use `model.set_params(params)`.
- **`description=None` and `note=None` clear the value.** Leave the argument out to keep the value.
- **The solver.** `params["solver"]["kind"]` is `"bem"` or `"fd"`. The geometry's `symmetry` (`axisymmetric`, `planar` or `none`) picks the form of the solver. Fast Adjust is gone: `params["solver"]["unit_fields"] = True` solves one field per electrode.
- **Revisions.** Each model has one `revision`. It changes when the name, the description, `params` or the geometry (a voltage, an electrode or the mesh) change. A model snapshot sends its revision with `update`, `set_params`, `set_geometry` and `set_voltage`. The engine then refuses the write with `RevisionConflict` when another writer changed the model, and nothing is saved. `runs.start` and `models.check` take `expected_revision` too.
- **Notices.** `models.get` lists what an update of the app changed in a model, in `notices`. A `removed_setting` notice stops the model from running until you dismiss it with `model.update(notices=[])`. An `outer_boundary_changed` notice does not stop a run.
- **Check before a run.** `model.check()` says whether a run would start, without starting it. `check.refusal` is `None` when the run can start, else the error that `runs.start` would raise. `check.checks` lists problems that do not stop the run.

```python
from ionforge.desktop import Engine, RevisionConflict


def set_focus(engine: Engine, model_id: str, volts: float) -> str:
    model = engine.models.get(model_id)
    try:
        change = model.set_voltage("Focus Electrode", volts)
    except RevisionConflict:
        model = engine.models.get(model_id)
        change = model.set_voltage("Focus Electrode", volts)
    return change.revision
```

## The cloud client is removed

0.10.0 removes the cloud API client: the modules `ionforge.client` and `ionforge.results`, the private module `ionforge._types`, the `client` extra and its `httpx` dependency, and the example `examples/run_simulation.py`.

- To run a simulation, use `ionforge.desktop` with the IonForge desktop app.
- To read a result, use `run.result()`. To keep the result file, use `run.export_result(path)`. To read per-particle data, use `run.export_particles(path, "final")`. To read the field, use `run.export_field(path)`, a NumPy `.npz` file.
- `ionforge.geometry` and `ionforge.particles` stay, with the same API. The geometry JSON format did not change.
