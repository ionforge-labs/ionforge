# Run settings reference (`params`)

This page describes every key of `params`, the run settings of a model in the IonForge desktop app. A script sets `params` through `ionforge.desktop`:

| Call | What it does with `params` |
| --- | --- |
| `engine.models.create(project_id=..., name=..., params=...)` | Stores the whole object in a new model. |
| `model.update(params=...)` | Applies a patch to the stored `params`. |
| `model.set_params(params)` | Replaces the stored `params`. |
| `model.run(params=...)` | Applies a patch for one run. The model keeps its own `params`. |
| `model.check(params=...)` | Applies a patch and checks the result. It starts no run. |

The page is written for someone who sets up a simulation from a paper or a lab notebook. For each key it gives the type, the unit, the range, whether the key is required, and what `null` does in a patch.

The key tables come from the `IonOpticsParams` schema of the engine protocol file (protocol 2): the input of `models.create` and `models.set_params`. The engine checks `params`, runs the solver and computes every number. The SDK sends `params` as you give them. It only writes a `Beam` object in its model form. It converts no value and computes no physics. To read the schema of the engine that you run, call `engine.get_protocol()`. The SDK's own copy is in `ionforge.desktop.types`, for example `ionforge.desktop.types.IonOpticsParams.model_json_schema()`.

`params` has ten sections. Every section is optional.

| Section | What it holds |
| --- | --- |
| [`solver`](#solver) | The field solver (`bem` or `fd`), its grid and the outer boundary. |
| [`beam`](#beam) | The particle source: a list of beam groups. |
| [`integrator`](#integrator) | The time stepping of each trajectory, and which trajectories to keep. |
| [`detector`](#detector-and-reference_ray) | Where particles are scored: a plane, a slit or an aperture. |
| [`reference_ray`](#detector-and-reference_ray) | The ray that the detector plane and the slit are measured along. |
| [`space_charge`](#space_charge) | The field of the beam's own charge. Off when absent. |
| [`magnetic_field`](#magnetic_field) | A static magnetic field from coils. |
| [`drag`](#drag) | A viscous drag force. |
| [`rf_drives`](#rf_drives) | Time-varying voltages on electrodes. |
| [`radial_aperture`](#radial_aperture) | A radial limit over a range of z. |

Electrode voltages are not in `params`. They are on the electrodes of the model's geometry: see [Voltages and ideal grids](#voltages-and-ideal-grids).

## Conventions

### Units

Every value is SI. Angles are in radians. A key that has a unit ends in that unit.

| Quantity | Unit | Name ends in | Example keys |
| --- | --- | --- | --- |
| Length, position, radius | metre (m) | `_m` | `origin_m`, `radius_m`, `plane_position_m` |
| Time, time step | second (s) | `_s` | `max_time_s`, `initial_step_s`, `value_s` |
| Voltage | volt (V) | `_v` | `dc_offset_v`, `amplitude_v` |
| Kinetic energy of one particle | electronvolt (eV) | `_ev` | `value_ev`, `fwhm_ev` |
| Current | ampere (A) | `_a` | `current_a` (beam group, coil) |
| Current per metre of depth | ampere per metre (A/m) | `_a_per_m` | `current_a_per_m` |
| Frequency | hertz (Hz) | `_hz` | `frequency_hz` (not an angular frequency) |
| Angle, phase | radian (rad) | `_rad` | `half_angle_rad`, `phase_rad` |
| Drag coefficient | kilogram per second (kg/s) | `_kg_per_s` | `coefficient_kg_per_s` |
| Emittance | metre radian (m rad) | `_m_rad` | `emittance_rms_m_rad` |
| Mass | atomic mass unit (u) | `_u` | `mass_u` (not kilograms) |
| Charge | elementary charge (e) | - | `charge_number` (a whole number) |

A key with no unit in its name is a count, a ratio, a direction or a word. One exception: `integrator.absolute_tolerance` is one number with no unit in its name. The solver uses it in metres for position and in metres per second for velocity.

The SDK has four constants to write a value in SI: `mm`, `um`, `deg` and `mrad`. Multiply to write a value. Divide to read a value in that unit.

```python
from ionforge.desktop import deg, mm

5 * mm  # 0.005 (metres)
2 * deg  # 0.03490658503988659 (radians)
```

### Names

- Every key is snake_case, such as `space_charge`, `max_time_s` and `current_a`.
- A key that is not in this reference is refused, at any depth. The SDK checks `params` before it sends them and raises a pydantic `ValidationError` (a `ValueError`) that names the key, such as `params.integrator.tmax` with `Extra inputs are not permitted`. Nothing is sent. Only a raw `engine.call` reaches the engine with such a key: the engine then refuses it with an `InvalidError`, reason `input.unknown_key`, message `Unknown key: params.integrator.tmax`. A key in a list item is named with its index, such as `params.rf_drives.0.phase` from the SDK and `params.rf_drives[0].phase` from the engine.
- A value of the wrong type or out of range, and a missing required key in what you send, also raise a pydantic `ValidationError` from the SDK, before anything is sent. The engine checks `params` again with the patch applied: a required key that the stored model and the patch both lack fails with an `InvalidError`, `Input validation failed at <path>. Missing: <key>`.
- An object with a `kind` is one of a set of forms. The `kind` picks the form, and each form has its own keys. A kind as a plain string, such as `"outer_boundary": "grounded_tube"`, is refused.

### Axes, origin, and the bounding box

The geometry builder (`ionforge.geometry.Geometry`) works in absolute coordinates:

- **z is the optical axis.** `Cylinder` and `Cone` extrude along +z: `geo.add(prim, z=z0)` places the primitive's base at `z = z0` and it extends to `z0 + length`. An `AnnularDisk` lies flat in the plane `z = z0`. A `Sphere` is centred at `z = z0`.
- **x and y are transverse.** Primitives are centred on the z axis, so the axis of rotational symmetry passes through `x = y = 0`. For an `axisymmetric` geometry this is the symmetry axis.
- **R-Z primitives live in the y = 0 half-plane.** `RzLine`, `RzRect` and `RzPolygon` take `(r, z)` coordinates (`RzPoint`, radius first, in metres) and write each vertex as `[r, 0, z]`, so x is the radius. `geo.add(prim, z=z0)` shifts them by `z0` along the axis. They need `symmetry="axisymmetric"`. Closed outlines are stored counter-clockwise with r as the first axis and z as the second. A clockwise input is reversed.
- **The origin is fixed at (0, 0, 0).** The builder does not recentre or offset geometry to fit the bounding box. You position every primitive with the `z=` argument, and x and y are centred on the axis by construction.
- **The bounding box is the size of the field domain.** `Geometry(bounding_box=(sx, sy, sz))` stores the box `size`. Give x and y the full diameter of the domain. Choose a box large enough to hold every electrode, with room for the field to decay.

The SDK sends the box size to the engine as the geometry's `domain.size_m`. In an axisymmetric model the domain radius is half the first number of `domain.size_m`. The engine takes no domain voltage: the SDK raises `ValueError` for a `bounding_box_voltage` other than 0. To choose what lies past the field grid, use [`solver.outer_boundary`](#outer-boundary).

Points in `params` use the same axes. In an axisymmetric model and in a planar model, a point or a direction in `params` has two numbers: `[r, z]` (radius first) or `[x, y]`. In a 3D model it has three.

### Symmetry and the solver

The geometry's `symmetry` is `axisymmetric` (rotational symmetry about z), `planar` or `none` (3D). It is on the geometry, not in `params`. `models.get` gives the model's `symmetry`.

`solver.kind` picks the solver: `bem` (boundary element) or `fd` (finite difference). The geometry's `symmetry` picks the form of that solver. The [outer boundary](#outer-boundary) table lists the pairs of `solver.kind` and `symmetry` that the engine takes.

## Changing `params`

### Patch and replace

- **`model.update(params=...)` applies a patch.** `engine.models.update(id, params=...)` does the same. A key you send replaces the stored value. An object you send, such as `integrator` or `solver.resolution`, changes only the keys in it. A key you leave out keeps its stored value.
- **A list replaces the stored list as a whole.** This is true for `beam.groups`, `magnetic_field.coils` and `rf_drives`. To change one beam group, read the model's `beam`, change the group, and send every group.
- **An object with a `kind` follows its `kind`.** This is true for `reference_ray`, `solver.outer_boundary` and `space_charge.model`. A patch with another `kind` replaces the stored object as a whole.
- **`model.set_params(params)` replaces all of `params`.** `engine.models.set_params(id, params=..., expected_revision=...)` does the same. A section you leave out is removed from the model.
- **A run patch changes one run only.** `model.run(params=...)` and `engine.runs.start(model_id, params=...)` apply a patch to the model's `params` by the same rules. The run uses the result. The model keeps its own `params`.
- **The engine checks the result.** It checks the model with the patch applied. You can send the `params` of `models.get` to a run unchanged. The run then uses the model's settings.

The `patches` section of the protocol file gives the rule of each key, the same for `models.update`, `models.check` and `runs.start`:

| `apply` | What a patch does |
| --- | --- |
| `merge` | Changes only the keys you send in the object. |
| `replace` | Replaces the stored value. |
| `tag` | An object with a `kind`. A patch with another `kind` replaces it. |

### `null` in a patch

In Python, `None` sends `null`. The column "`null` in a patch" in the key tables gives what `null` does for that key:

| Rule | What `null` does |
| --- | --- |
| `clear` | Removes the key from the stored `params`. |
| `reset` | Sets the key back to its default value. |
| `literal` | Stores `null`. For example, `"space_charge": None` turns space charge off. |
| `refused` | The engine refuses the patch. |

A key table with no such column is for the keys of a list item. A list is sent whole, so its items have no patch rule. `null` for all of `params` is refused.

```python
model = model.update(params={"space_charge": None, "integrator": {"max_time_s": None}})
```

This patch turns space charge off and sets `integrator.max_time_s` back to its default value.

### Notices

An update of the app can change a stored model. `models.get` lists each change in `notices`:

- `removed_setting`: the model used a setting that this version does not have, such as Fast Adjust or a 3D mirror symmetry. The engine refuses a run of the model, with the reason `model.check_failed.removed_setting`, until you dismiss the notice. `keys` lists each removed key, with the value that was stored.
- `outer_boundary_changed`: the update set an outer boundary on a model that stated none. It does not stop a run.

To dismiss notices, send the notices to keep. `model.update(notices=[])` dismisses them all. An update can only drop notices.

### Top-level keys

<!-- keys: (top) -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `solver` | object | - | no | - | - | `clear` |
| `beam` | object | - | no | - | - | `clear` |
| `integrator` | object | - | no | - | - | `clear` |
| `detector` | object | - | no | - | - | `clear` |
| `reference_ray` | object with a `kind` | - | no | - | - | `clear` |
| `space_charge` | object, or `null` | - | no | - | - | `literal` |
| `magnetic_field` | object, or `null` | - | no | - | - | `literal` |
| `drag` | object, or `null` | - | no | - | - | `literal` |
| `rf_drives` | list of objects | - | no | - | - | `clear` |
| `radial_aperture` | object, or `null` | - | no | - | - | `literal` |

In the tables below, "Default" is the default that the protocol file states. "-" means that the protocol file states none. "Range" is the range that the protocol file states.

## `solver`

Selects the field solver and its grid.

<!-- keys: solver -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `kind` | `bem` or `fd` | - | no | - | - | `clear` |
| `unit_fields` | `true` or `false` | - | no | - | - | `clear` |
| `resolution` | object | - | no | - | - | `clear` |
| `outer_boundary` | object with a `kind` | - | no | - | - | `clear` |

`kind` values:

| Value | Solver | Geometry `symmetry` (from the outer boundary table) |
| --- | --- | --- |
| `bem` | Boundary element | `axisymmetric` or `none` (3D) |
| `fd` | Finite difference | `axisymmetric` or `planar` |

A model with no `solver` section uses the default solver of its geometry.

### `unit_fields`

`unit_fields: true` solves one field per electrode. A voltage change then re-traces without a new solve.

### `resolution`

Every key is optional. Which keys apply depends on the solver:

- `n_points_r`, `n_points_z`, `n_points_x` and `n_points_y` are the grid points of the finite-difference solver. In an axisymmetric model, `n_points_r` is 101 when absent.
- `n_segments` and `quadrature_order` are for the boundary-element solver.
- `relative_tolerance` and `max_iterations` are for an iterative field solve.

<!-- keys: solver.resolution -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `n_segments` | integer | - | no | >= 1 | - | `clear` |
| `quadrature_order` | integer | - | no | >= 1 | - | `clear` |
| `relative_tolerance` | number | - | no | > 0 | - | `clear` |
| `max_iterations` | integer | - | no | >= 1 | - | `clear` |
| `n_points_r` | integer | - | no | >= 1 | - | `clear` |
| `n_points_z` | integer | - | no | >= 1 | - | `clear` |
| `n_points_x` | integer | - | no | >= 1 | - | `clear` |
| `n_points_y` | integer | - | no | >= 1 | - | `clear` |
| `z_max_m` | number | m | no | - | - | `clear` |

### Outer boundary

`solver.outer_boundary` states what lies past the edge of the field grid. It is an object with a `kind`:

| `kind` | The edge of the grid |
| --- | --- |
| `open` | Open space: the potential falls to 0 V far from the electrodes. No face of the grid is a conductor. |
| `grounded_box` | Every face is a conductor at 0 V. |
| `grounded_tube` | The `r_max` face is a conductor at 0 V. The two end faces are mirrors. |
| `walls` | Each face on its own, in `faces`: `r_max`, `z_min` and `z_max`, each `grounded` (a conductor at 0 V) or `mirror` (a symmetry plane: the potential does not change across it). |

Each solver takes only some kinds:

| `solver.kind` and geometry `symmetry` | Takes | When absent |
| --- | --- | --- |
| `fd`, `axisymmetric` | `open`, `grounded_box`, `grounded_tube`, `walls` | `open` |
| `bem`, `axisymmetric` | `open` | `open` |
| `fd`, `planar` | `grounded_box` | `grounded_box` |
| `bem`, `none` (3D) | `open` | `open` |

A model always states its boundary. When a model or a run gets a `solver` section with no `outer_boundary`, it stores the default of the solver that runs it. `models.update` saves any kind. A run refuses a kind that its solver does not take, with `invalid`, and makes no run. The message names the solver, the kind and the kinds to choose from, for example `BEM - axisymmetric does not take the outer boundary Grounded tube. Choose Open space.`

<!-- keys: solver.outer_boundary -->
| `kind` | Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `open` | - | no other key | - | - | - | - | - |
| `grounded_box` | - | no other key | - | - | - | - | - |
| `grounded_tube` | - | no other key | - | - | - | - | - |
| `walls` | `faces` | object | - | yes | - | - | `refused` |

<!-- keys: solver.outer_boundary.faces -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `r_max` | `grounded` or `mirror` | - | yes | - | - | `refused` |
| `z_min` | `grounded` or `mirror` | - | yes | - | - | `refused` |
| `z_max` | `grounded` or `mirror` | - | yes | - | - | `refused` |

`outer_boundary.kind` is required, and `null` for it is `refused`.

## `beam`

The particle source. `beam` is `{"groups": [...]}`, a list of beam groups. Build it with `ionforge.desktop.beam` (see [Examples](#examples)): the builders check their values, and their docstrings give each unit and range. The argument names of the builders are the keys below.

<!-- keys: beam -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `groups` | list of objects | - | yes | at most 64 items | - | `refused` |

`beam` has one key, `groups`, and the list is always sent whole. To change one value of a group, such as `n_particles`, read the model's `beam`, change the value, and send every group. `{"beam": {"n_particles": 7}}` is refused: the SDK raises a pydantic `ValidationError` for `params.beam.n_particles` before anything is sent.

### A beam group

Each group has an `id`, a `name` and a `source`. A group with `enabled: false` stays in the model and is not launched. `color` is the color of the group's rays and results in the app. A run does not use it.

<!-- keys: beam.groups[] -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `id` | text | - | yes | 1 to 64 characters, letters, digits, `_`, `-` | - |
| `name` | text | - | yes | 1 to 64 characters, no control character, no space at either end | - |
| `enabled` | `true` or `false` | - | no | - | `true` |
| `color` | `orange` or `sky_blue` or `green` or `yellow` or `blue` or `vermilion` or `pink` | - | no | - | - |
| `source` | object with a `kind` | - | yes | - | - |

### `source`

A source of kind `distribution` is sampled by the engine. A source of kind `particle_list` launches a stored particle list.

<!-- keys: beam.groups[].source -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `distribution` | `species` | object | - | yes | - | - |
| `distribution` | `n_particles` | integer | - | yes | >= 1, <= 1000000 | - |
| `distribution` | `seed` | integer | - | yes | >= 0 | - |
| `distribution` | `current_a` | number | A | no | >= 0 | - |
| `distribution` | `current_a_per_m` | number | A/m | no | >= 0 | - |
| `distribution` | `frame` | object | - | yes | - | - |
| `distribution` | `revolve` | `true` or `false` | - | no | - | `false` |
| `distribution` | `transverse` | object with a `kind` | - | yes | - | - |
| `distribution` | `energy` | object with a `kind` | - | yes | - | - |
| `distribution` | `time` | object with a `kind` | - | yes | - | - |
| `particle_list` | `particle_list` | object | - | yes | - | - |

- `seed` is the random seed. The same seed and the same settings give the same particles. Vary it to draw a new sample of the same distribution.
- `n_particles` is the number of particles. More particles reduce the statistical noise of the results, at the cost of run time.
- `current_a` is the steady current of the whole group, in A. Space charge needs it in an axisymmetric model.
- `current_a_per_m` is the current per metre of depth, in A/m, in a planar model.
- `revolve: true` turns each particle by a random angle about the z axis. It is for axisymmetric models only.

<!-- keys: beam.groups[].source.particle_list -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `sha256` | text | - | yes | 64 characters, lower-case hex digits | - |
| `n_particles` | integer | - | yes | >= 1, <= 1000000 | - |

### `species` and `frame`

`species` is the particle. `mass_u` is the mass in u (1 u is about the mass of a proton). `charge_number` is the charge as a whole number of elementary charges.

`frame` is the start point (`origin_m`) and the direction of the beam axis (`axis`). In an axisymmetric model it has two numbers per vector (`[r, z]`, radius first). In a planar model it has two numbers (`[x, y]`). In a 3D model it has three numbers, and `u`, a direction across the beam.

<!-- keys: beam.groups[].source.species -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `mass_u` | number | u | yes | > 0 | - |
| `charge_number` | integer | e | yes | 32-bit signed | - |

<!-- keys: beam.groups[].source.frame -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `origin_m` | list of 2 or 3 numbers | m | yes | - | - |
| `axis` | list of 2 or 3 numbers | - | yes | - | - |
| `u` | list of 3 numbers | - | no | - | - |

### `transverse`

The spread of the beam across its axis. Kind `separable` gives a position law and a direction law. Kind `twiss` gives Twiss parameters for the two planes `u` and `v`.

<!-- keys: beam.groups[].source.transverse -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `separable` | `position` | object with a `kind` | - | yes | - | - |
| `separable` | `direction` | object with a `kind` | - | yes | - | - |
| `twiss` | `profile` | `gaussian` or `kv` | - | yes | - | - |
| `twiss` | `u` | object | - | yes | - | - |
| `twiss` | `v` | object | - | yes | - | - |

A Twiss plane (`u` and `v`):

<!-- keys: beam.groups[].source.transverse.u, beam.groups[].source.transverse.v -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `alpha` | number | - | yes | - | - |
| `beta_m` | number | m | yes | > 0 | - |
| `emittance_rms_m_rad` | number | m rad | yes | >= 0 | - |

`position`, the start point across the beam:

<!-- keys: beam.groups[].source.transverse.position -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `point` | - | no other key | - | - | - | - |
| `line` | `half_extent_m` | list of 3 numbers | m | yes | - | - |
| `disk` | `radius_m` | number | m | yes | >= 0 | - |
| `disk` | `inner_radius_m` | number | m | no | >= 0 | `0.0` |
| `rectangle` | `half_width_u_m` | number | m | yes | >= 0 | - |
| `rectangle` | `half_width_v_m` | number | m | yes | >= 0 | - |
| `gaussian` | `std_u_m` | number | m | yes | >= 0 | - |
| `gaussian` | `std_v_m` | number | m | yes | >= 0 | - |
| `gaussian` | `std_w_m` | number | m | no | >= 0 | `0.0` |

`direction`, the start direction:

<!-- keys: beam.groups[].source.transverse.direction -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `parallel` | - | no other key | - | - | - | - |
| `gaussian` | `slope_std` | number | - | yes | >= 0, <= 1.0 | - |
| `uniform_cone` | `half_angle_rad` | number | rad | yes | >= 0, <= 1.5707963267948966 | - |

`slope_std` is the standard deviation of the slope across the beam (transverse speed over axial speed). It is not an angle. `half_angle_rad` is in radians: write `2 * deg` for 2 degrees.

### `energy` and `time`

`energy` is the kinetic energy of one particle, in eV. `time` is the start time of a particle, in s.

<!-- keys: beam.groups[].source.energy -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `fixed` | `value_ev` | number | eV | yes | > 0 | - |
| `uniform` | `min_ev` | number | eV | yes | > 0 | - |
| `uniform` | `max_ev` | number | eV | yes | > 0 | - |
| `gaussian` | `center_ev` | number | eV | yes | > 0 | - |
| `gaussian` | `fwhm_ev` | number | eV | yes | >= 0 | - |

<!-- keys: beam.groups[].source.time -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `fixed` | `value_s` | number | s | yes | >= -1000.0, <= 1000.0 | - |
| `uniform` | `start_s` | number | s | yes | >= -1000.0, <= 1000.0 | - |
| `uniform` | `end_s` | number | s | yes | >= -1000.0, <= 1000.0 | - |
| `gaussian` | `center_s` | number | s | yes | >= -1000.0, <= 1000.0 | - |
| `gaussian` | `fwhm_s` | number | s | yes | >= 0 | - |

## `integrator`

The adaptive time stepping of each trajectory. Every key is optional and has a default. `null` for a key sets it back to its default.

<!-- keys: integrator -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `mechanics` | `relativistic` or `classical` | - | no | - | `"relativistic"` | `reset` |
| `initial_step_s` | number | s | no | > 0 | `1e-12` | `reset` |
| `min_step_s` | number | s | no | > 0 | `1e-16` | `reset` |
| `max_step_s` | number | s | no | > 0 | `1e-09` | `reset` |
| `relative_tolerance` | number | - | no | > 0 | `1e-09` | `reset` |
| `absolute_tolerance` | number | - | no | > 0 | `1e-15` | `reset` |
| `max_steps` | integer | - | no | >= 1 | `20000` | `reset` |
| `max_time_s` | number | s | no | > 0 | `1e-06` | `reset` |
| `trajectory_step_interval` | integer | - | no | >= 1 | `10` | `reset` |
| `store_trajectories` | `true` or `false` | - | no | - | `true` | `reset` |

- `mechanics` picks relativistic or classical equations of motion.
- `initial_step_s`, `min_step_s` and `max_step_s` bound the step.
- `relative_tolerance` (a ratio) and `absolute_tolerance` set the step error. `absolute_tolerance` is in metres for position and in metres per second for velocity.
- `store_trajectories` keeps the trajectories. `trajectory_step_interval` keeps every n-th step of them.
- `max_time_s` is the longest time a particle may fly. A template's value fits that template's domain. In a longer domain, or with slower particles, particles reach it before the exit. They count as not transmitted, so `transmission` can read 0. The result then has the warning `unfinished_particles`, and its termination counts show `reached_t_max`. Set `max_time_s` above the time of flight: the path length divided by the particle speed. `tof_mean_s` of a good run shows the time of flight.

## `detector` and `reference_ray`

`detector` sets where particles are scored.

<!-- keys: detector -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `kind` | `aperture` or `plane` or `slit` | - | no | - | - | `clear` |
| `plane_position_m` | number, or `null` | m | no | - | - | `literal` |
| `slit_center_m` | number, or `null` | m | no | - | - | `literal` |
| `slit_half_width_m` | number, or `null` | m | no | - | - | `literal` |

- `plane_position_m` places the detector plane along the reference ray.
- `slit_center_m` and `slit_half_width_m` place the slit along the reference ray. `slit_half_width_m` is half the slit's width: the slit opens over `slit_center_m ± slit_half_width_m`. The app's "Slit width" box shows twice this value.

`reference_ray` is the ray that the detector plane, the slit and the exit point are measured along. It is an object with a `kind`:

- `{"kind": "follow_group", "beam_group_id": ...}` follows a beam group. The plane moves when the beam turns.
- `{"kind": "fixed", "origin_m": [...], "direction": [...]}` pins the ray in model coordinates: two numbers in an axisymmetric or planar model, three in a 3D model. The plane stays when the beam turns. A particle list has no axis to follow: pin the ray for it.

With no `detector.plane_position_m`, the plane lies just inside the domain face that the ray points to, in every model type. For example, an axisymmetric ray along -z puts it at the `z_min` end. An axisymmetric model refuses a ray with no z component, in either kind.

<!-- keys: reference_ray -->
| `kind` | Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `follow_group` | `beam_group_id` | text | - | yes | 1 to 64 characters, letters, digits, `_`, `-` | - | `refused` |
| `fixed` | `origin_m` | list of 2 or 3 numbers | m | yes | - | - | `refused` |
| `fixed` | `direction` | list of 2 or 3 numbers | - | yes | - | - | `refused` |

## `space_charge`

Space charge is the field of the beam's own charge. It is off when `params` has no `space_charge` section, or when `space_charge` is `null`. To turn it on, set `space_charge` to `{"model": {"kind": "mean_field"}}` and give each beam group a current.

The mean-field model traces rays, puts their charge on the field grid, solves the field of that charge and traces again, until the field stops changing. Each solve of the beam's field is a pass.

<!-- keys: space_charge -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `model` | object with a `kind` | - | yes | - | - | `refused` |

<!-- keys: space_charge.model -->
| `kind` | Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `mean_field` | `max_passes` | integer | - | no | >= 1 | - | `clear` |
| `mean_field` | `relative_tolerance` | number | - | no | > 0 | - | `clear` |
| `mean_field` | `n_field_particles` | integer | - | no | >= 100, <= 200000 | - | `clear` |

When a key of `model` is absent, the engine uses these values:

| Key | Meaning | When absent |
| --- | --- | --- |
| `max_passes` | The most passes the run makes. Check passes count too. | 60 |
| `relative_tolerance` | The tolerance, as a fraction of the run's reference potential. | 0.001 |
| `n_field_particles` | The particles traced for the beam's field, for each beam group that carries current. | The group's `n_particles`, but at least 10000 and at most 200000 |

The current goes in the `source` of each beam group, not in `space_charge`:

- An axisymmetric model takes `current_a`, in amperes.
- A planar model takes `current_a_per_m`, in amperes per metre of depth.
- Every group states its current. A group with no current states `0`.

A group that carries current must also meet these rules:

- Its `time` has the kind `fixed` (a steady beam).
- In an axisymmetric model, the source is round about the z axis: on the axis and along z, or with `revolve: true`.
- In an axisymmetric model, the source is at least 5 radial grid cells wide. Widen the source, or raise `solver.resolution.n_points_r`.
- In a planar model, the source has a width. A planar source on one line fails.

A 3D model with space charge is refused. A run that does not reach its tolerance is `completed`, but its result's verdict is `not_usable` with the reason `result.not_within_tolerance.space_charge`. With the SDK, reading the numbers of that result raises `UnusableResult`.

## `magnetic_field`

A static magnetic field from a list of coils. Each coil has a `kind`: `circular_loop`, `solenoid` or `helmholtz`. `center_m` is the center of the coil, `axis` its direction, `radius_m` its radius and `current_a` its current. A solenoid also has `n_turns` and `length_m`. A Helmholtz pair also has `spacing_m`, and `n_turns` with the default 1.

<!-- keys: magnetic_field -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `coils` | list of objects | - | yes | - | - | `refused` |

<!-- keys: magnetic_field.coils[] -->
| `kind` | Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- | --- |
| `circular_loop` | `center_m` | list of 3 numbers | m | yes | - | - |
| `circular_loop` | `axis` | list of 3 numbers | - | yes | - | - |
| `circular_loop` | `radius_m` | number | m | yes | > 0 | - |
| `circular_loop` | `current_a` | number | A | yes | - | - |
| `solenoid` | `center_m` | list of 3 numbers | m | yes | - | - |
| `solenoid` | `axis` | list of 3 numbers | - | yes | - | - |
| `solenoid` | `radius_m` | number | m | yes | > 0 | - |
| `solenoid` | `current_a` | number | A | yes | - | - |
| `solenoid` | `n_turns` | integer | - | yes | >= 1 | - |
| `solenoid` | `length_m` | number | m | yes | > 0 | - |
| `helmholtz` | `center_m` | list of 3 numbers | m | yes | - | - |
| `helmholtz` | `axis` | list of 3 numbers | - | yes | - | - |
| `helmholtz` | `radius_m` | number | m | yes | > 0 | - |
| `helmholtz` | `current_a` | number | A | yes | - | - |
| `helmholtz` | `n_turns` | integer | - | no | >= 1 | `1` |
| `helmholtz` | `spacing_m` | number | m | yes | > 0 | - |

`"magnetic_field": None` in a patch turns the magnetic field off.

## `drag`

A viscous drag force, with one coefficient in kg/s.

<!-- keys: drag -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `coefficient_kg_per_s` | number | kg/s | yes | > 0 | - | `refused` |

## `rf_drives`

A list of RF drives. Each drive puts a time-varying voltage on one electrode of the geometry. `electrode_id` is the `id` of that electrode. A drive has a DC offset (`dc_offset_v`), an amplitude (`amplitude_v`), a frequency (`frequency_hz`) and a phase (`phase_rad`). `frequency_hz` is in hertz, not an angular frequency: divide an angular frequency in rad/s by 2π. `phase_rad` is in radians, not degrees. The list is sent whole.

<!-- keys: rf_drives[] -->
| Key | Type | Unit | Required | Range | Default |
| --- | --- | --- | --- | --- | --- |
| `electrode_id` | text | - | yes | at least 1 character | - |
| `dc_offset_v` | number | V | yes | - | - |
| `amplitude_v` | number | V | yes | - | - |
| `frequency_hz` | number | Hz | yes | > 0 | - |
| `phase_rad` | number | rad | no | - | `0.0` |

## `radial_aperture`

A radial limit `r_max_m` over the range of z from `z_min_m` to `z_max_m`. All three keys are required.

<!-- keys: radial_aperture -->
| Key | Type | Unit | Required | Range | Default | `null` in a patch |
| --- | --- | --- | --- | --- | --- | --- |
| `r_max_m` | number | m | yes | > 0 | - | `refused` |
| `z_min_m` | number | m | yes | - | - | `refused` |
| `z_max_m` | number | m | yes | - | - | `refused` |

The engine checks `params` with the patch applied. On a model with no `radial_aperture`, a patch with only `r_max_m` fails with `Input validation failed at params.radial_aperture. Missing: params.radial_aperture.z_max_m, params.radial_aperture.z_min_m`.

## Voltages and ideal grids

`params` has no voltages. A run takes its electrode voltages from the electrodes of the model's geometry. Read them with `model.get_geometry()` (`voltage_v` of each electrode). Change one with `model.set_voltage(name, volts)`.

An electrode with `"ideal_grid": true` in the geometry is an ideal grid. It holds its voltage in the field solve, and particles pass through it. It is a key of the geometry, not of `params`. A run with an ideal grid needs `solver.kind` `fd` and a model that is not 3D.

## From 0.9

The keys of 0.9 have new names, and each old name is refused: the SDK raises a pydantic `ValidationError` before anything is sent. A script that takes a new name and keeps an old number gets a wrong result and no error, so check the unit of each value. The renamed keys that a 0.9 script is most likely to use:

| 0.9 key | Key now | Note |
| --- | --- | --- |
| `solver.solver_type` | `solver.kind` | `bem` or `fd`. The geometry's `symmetry` picks the form. |
| `solver.resolution.nr`, `nz`, `nx`, `ny` | `solver.resolution.n_points_r`, `n_points_z`, `n_points_x`, `n_points_y` | |
| `solver.resolution.rtol`, `max_iter`, `z_max` | `solver.resolution.relative_tolerance`, `max_iterations`, `z_max_m` | |
| `integrator.dt_init`, `dt_min`, `dt_max` | `integrator.initial_step_s`, `min_step_s`, `max_step_s` | Still in seconds. The number is the same. |
| `integrator.rtol`, `atol` | `integrator.relative_tolerance`, `absolute_tolerance` | |
| `integrator.t_max` | `integrator.max_time_s` | |
| `integrator.store_every` | `integrator.trajectory_step_interval` | |
| `ensemble` | `detector` | |
| `ensemble.slit_centre`, `slit_half_width` | `detector.slit_center_m`, `slit_half_width_m` | |
| `ensemble.store_trajectories` | `integrator.store_trajectories` | |
| `spaceCharge` | `space_charge` | The current moves to each beam group: `current_a`. |
| `magneticField` | `magnetic_field` | |
| `magneticField.coils[].type` | `magnetic_field.coils[].kind` | |
| `magneticField.coils[].centre`, `length`, `spacing` | `magnetic_field.coils[].center_m`, `length_m`, `spacing_m` | Lengths keep their number: they were in metres before. |
| `callbacks` | (removed: `drag`, `rf_drives` and `radial_aperture` move up) | |
| `callbacks.drag.drag_coeff` | `drag.coefficient_kg_per_s` | |
| `callbacks.radial_aperture.r_max`, `z_min`, `z_max` | `radial_aperture.r_max_m`, `z_min_m`, `z_max_m` | |
| `symmetry.mirrorMode` | (removed) | |
| `beam.groups[].source.transverse.direction.half_angle_deg` | `beam.groups[].source.transverse.direction.half_angle_rad` | The unit changes from degrees to radians. |

The beam is now a list of groups (see [`beam`](#beam)). A `params` object with a flat beam, for example one with `beam.E_nominal`, is refused. `fast_adjust` has no key in `params`: voltages are on the geometry. An RF drive has `frequency_hz` in Hz, where 0.9 had `omega` in rad/s. [Upgrading to ionforge 0.10](upgrading-to-0.10.md) lists every change.

## Examples

These examples use a model copied from the Einzel Lens template, an axisymmetric lens.

### Patch the stored settings

`model.update` applies a patch and returns the model's new state. The other keys of `integrator` and `detector` keep their stored values.

```python
from ionforge.desktop import mm

model = model.update(params={"integrator": {"max_time_s": 2e-6}})
model = model.update(params={"detector": {"plane_position_m": 10 * mm}})
check = model.check()
if check.refusal is not None:
    print(check.refusal.reason, check.refusal.message)
```

### Change one run only

`model.run(params=...)` applies a patch for this run. The model keeps its own `params`.

```python
from ionforge.desktop import mm

run = model.run(
    params={
        "integrator": {"max_time_s": 4e-7},
        "detector": {"plane_position_m": 10 * mm},
    }
)
```

### Build a beam

This run has a round beam of radius 2 mm on the axis, with a current of 1 nA and space charge on. In an axisymmetric model the frame has two numbers per vector, `[r, z]`. `beam.groups` is a list, so the run sends the whole group. A `Beam` can go in `params` as it is: the SDK writes it with `Beam.to_model()`.

```python
from ionforge.desktop import mm
from ionforge.desktop.beam import (
    Beam,
    Disk,
    Distribution,
    FixedEnergy,
    FixedTime,
    Frame,
    Group,
    Parallel,
    Separable,
    Species,
)

beam = Beam(
    [
        Group(
            id="beam",
            name="beam",
            source=Distribution(
                species=Species(mass_u=40, charge_number=1),
                n_particles=50,
                seed=42,
                frame=Frame(origin_m=[0, -15 * mm], axis=[0, 1]),
                transverse=Separable(position=Disk(radius_m=2 * mm), direction=Parallel()),
                energy=FixedEnergy(value_ev=1000),
                time=FixedTime(value_s=0),
                current_a=1e-9,
            ),
        )
    ]
)
run = model.run(
    params={"beam": beam, "space_charge": {"model": {"kind": "mean_field", "max_passes": 20}}}
)
```
