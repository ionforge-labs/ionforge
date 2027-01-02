# IonForge

Open-source charged particle optics toolkit.

The SDK provides parametric geometry primitives for building simulation meshes, Pydantic v2 serialization models, STL mesh import/export with quality metrics, and a module that drives the IonForge desktop app from Python.

## Installation

```bash
uv add ionforge
```

Python 3.11 or later is required.

To drive the desktop app, install the SDK version made for your app version:

- `ionforge` 0.11.0 needs IonForge desktop 0.2.0-pre.15 or later. It speaks engine protocol 2.2.
- `ionforge` 0.10.0 is the version for IonForge desktop 0.2.0-pre.12 to 0.2.0-pre.14: `pip install "ionforge==0.10.0"`.
- `ionforge` 0.9.1 is the last version for IonForge desktop 0.2.0-pre.11: `pip install "ionforge==0.9.1"`.

0.10.0 removes the cloud API client (`ionforge.client` and `ionforge.results`). To update a script from 0.9, read [Upgrading to ionforge 0.10](docs/upgrading-to-0.10.md). The changes are in the [changelog](CHANGELOG.md). Then go to [Drive the desktop app from Python](#drive-the-desktop-app-from-python).

## Quick Start

```python
from ionforge.geometry import Geometry, Cylinder, AnnularDisk

geo = Geometry(bounding_box=(0.1, 0.1, 0.2))

geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube_1"))
geo.add(AnnularDisk(inner_radius=0.005, outer_radius=0.01, voltage=0, name="aperture"), z=0.06)
geo.add(Cylinder(r=0.01, length=0.05, voltage=50, name="tube_2"), z=0.07)

serialized = geo.to_serialized_geometry()
errors = serialized.validate_consistency()  # [] if valid
```

## Examples

Runnable scripts are in the [`examples/`](examples/) directory. Run any of them with:

```bash
uv run python examples/<name>.py
```

### Parametric primitives

Build geometry using `Cylinder`, `AnnularDisk`, `Cone`, and `Sphere` primitives. Each primitive takes a `voltage`, `name`, and `n_segments` (default 32) for mesh resolution.

Lengths and positions are in metres. The builder works in absolute coordinates:

- **z is the optical axis.** `Cylinder` and `Cone` extrude along +z: `geo.add(prim, z=z0)` places the base at `z = z0`. An `AnnularDisk` lies flat in the plane `z = z0`. A `Sphere` is centred at `z = z0`.
- **x and y are transverse.** Primitives are centred on the z axis.
- **The origin is fixed at (0, 0, 0).** The builder does not recentre geometry to fit the bounding box. Position every primitive with the `z=` argument.
- **The bounding box is the full size of the domain.** Give x and y the full diameter. The desktop engine reads it as a box centred on the origin.

```python
from ionforge.geometry import Geometry, Cylinder, AnnularDisk, Cone, Sphere

geo = Geometry(bounding_box=(0.1, 0.1, 0.3))

# Drift tube
geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube_1"))

# Aperture plate
geo.add(
    AnnularDisk(inner_radius=0.003, outer_radius=0.01, voltage=0, name="aperture"),
    z=0.06,
)

# Tapered section
geo.add(
    Cone(bottom_radius=0.01, top_radius=0.005, length=0.03, voltage=-50, name="taper"),
    z=0.07,
)

# Second tube
geo.add(Cylinder(r=0.005, length=0.05, voltage=100, name="tube_2"), z=0.10)

serialized = geo.to_serialized_geometry()
```

See [`examples/build_geometry.py`](examples/build_geometry.py) for a full runnable version.

### R-Z primitives

For an axisymmetric geometry you can describe each electrode by its cross-section in the (r, z) half-plane instead of a 3-D mesh. All lengths are SI metres and voltages are volts.

- `RzRect(r=(inner, outer), z=(start, end))`: a solid ring between two radii and two axial positions (a thick tube or plate).
- `RzLine(start=(r, z), end=(r, z))`: a thin segment (a tube wall, a flat plate, or a cone).
- `RzPolygon(points=[(r, z), ...])`: any closed outline. It must be a simple polygon (no repeated corner, no crossing or overlapping sides, non-negligible area). Stored points always run counter-clockwise with r as the first axis and z as the second; a clockwise outline is reversed.

`RzPoint` is the `(r, z)` tuple type, radius first. Points may be tuples, lists or NumPy arrays of real numbers. Each primitive is written as 2-vertex line-segment faces with vertices at `[r, 0, z]`, and needs `symmetry="axisymmetric"`. `geo.visualize()` draws an R-Z-only geometry as a 2-D (z, r) plot.

```python
from ionforge.geometry import Geometry, RzRect

# Same box convention as any geometry: the outline is revolved about z, so
# x and y are both the full diameter of the domain.
geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
for name, z0, volts in [("in", -0.011, 0.0), ("mid", -0.003, -700.0), ("out", 0.005, 0.0)]:
    geo.add(RzRect(r=(0.005, 0.015), z=(z0, z0 + 0.005), voltage=volts, name=name))

serialized = geo.to_serialized_geometry()
```

### STL import and export

Load a mesh from an STL file, inspect quality metrics, and re-export.

```python
from ionforge.geometry.stl_import import load_stl, mesh_stats, write_stl

# Load STL with mm -> metres conversion
triangles = load_stl("model.stl", scale_factor=1e-3)

# Print mesh quality statistics
stats = mesh_stats(triangles, verbose=True)
# Mesh statistics:
#   Triangles: 2  (0 degenerate, 2 valid)
#   Total area: 1.00 mm²
#   Edge range: 1.000 – 1.414 mm
#   Aspect ratio: mean=2.00  max=2.00

# Export as binary STL
write_stl("output.stl", triangles, name="my_mesh")
```

See [`examples/stl_round_trip.py`](examples/stl_round_trip.py) for a self-contained runnable version.

### Visualization

Geometry can be rendered in 3-D with three backends: **matplotlib** (default, no extra deps), **plotly** (interactive, great for Jupyter/Colab), and **pyvista** (full VTK).

```python
geo = Geometry(bounding_box=(0.06, 0.06, 0.12))
geo.add(Cylinder(r=0.01, length=0.03, voltage=0, name="tube"))
# ... build geometry ...

geo.visualize()                          # matplotlib (default)
geo.visualize(backend="plotly")          # interactive HTML widget
geo.visualize(backend="pyvista")         # VTK 3-D window
```

Color by group name or by voltage (auto-selected when every group has a voltage):

```python
geo.visualize(color_by="voltage")        # blue–white–red diverging colourmap
geo.visualize(color_by="group")          # per-group hex colours
```

| Colour by voltage | Colour by group |
|---|---|
| ![voltage](docs/images/viz_voltage.png) | ![group](docs/images/viz_group.png) |

You can also render a `SerializedGeometry` directly:

```python
from ionforge.geometry.visualization import render

render(serialized, backend="plotly", color_by="voltage", opacity=0.8)
```

Install optional visualization backends:

```bash
uv add ionforge --extra viz-plotly    # plotly only
uv add ionforge --extra viz-pyvista   # pyvista only
uv add ionforge --extra viz           # all visualization deps
```

Per-backend examples:

- [`examples/viz_matplotlib.py`](examples/viz_matplotlib.py) - static 3-D plot (no extra deps)
- [`examples/viz_plotly.py`](examples/viz_plotly.py) - interactive HTML widget
- [`examples/viz_pyvista.py`](examples/viz_pyvista.py) - full VTK 3-D window

See also [`examples/visualize_geometry.py`](examples/visualize_geometry.py) for a CLI version with `--backend` and `--color-by` flags.

### JSON round-trip

Geometry models use snake_case in Python and camelCase when serialized to JSON. Both naming conventions are accepted when parsing.

```python
import json
from ionforge.geometry import SerializedGeometry

# Serialize to camelCase JSON
camel_json = json.dumps(serialized.model_dump(by_alias=True), indent=2)
# {"version": 1, "units": "m", "boundingBox": {...}, "groupOrder": [...], ...}

# Parse from camelCase
parsed = SerializedGeometry.model_validate_json(camel_json)

# Parse from snake_case (also works)
parsed = SerializedGeometry.model_validate({
    "version": 1,
    "units": "m",
    "vertices": [],
    "edges": [],
    "faces": [],
    "bounding_box": {"size": [1, 1, 1], "voltage": 0},
    "groups": [],
    "group_order": [],
})
```

See [`examples/json_round_trip.py`](examples/json_round_trip.py) for the full runnable version.

### JSON Schema generation

Every serialization model is a Pydantic model, so you can emit a standard JSON Schema straight from it - handy for validation or for generating types in other languages:

```python
import json
from ionforge.geometry import SerializedGeometry

schema = SerializedGeometry.model_json_schema()
print(json.dumps(schema, indent=2))
```

See [`examples/export_schema.py`](examples/export_schema.py) for a runnable version that writes the schema to stdout:

```bash
uv run python examples/export_schema.py > geometry-schema.json
```

### Low-level model API

For full control, construct `SerializedGeometry` directly from vertices, edges, faces, and groups:

```python
from ionforge.geometry import (
    BoundingBox, Edge, Face, Group, SerializedGeometry, Vertex,
)

geo = SerializedGeometry(
    vertices=[
        Vertex(id="v0", position=(0.0, 0.0, 0.0)),
        Vertex(id="v1", position=(0.1, 0.0, 0.0)),
        Vertex(id="v2", position=(0.05, 0.1, 0.0)),
    ],
    edges=[
        Edge(id="e0", v0="v0", v1="v1", face_ids=["f0"]),
        Edge(id="e1", v0="v1", v1="v2", face_ids=["f0"]),
        Edge(id="e2", v0="v2", v1="v0", face_ids=["f0"]),
    ],
    faces=[
        Face(id="f0", vertex_ids=["v0", "v1", "v2"], edge_ids=["e0", "e1", "e2"]),
    ],
    bounding_box=BoundingBox(size=(0.2, 0.2, 0.2), voltage=0.0),
    groups=[
        Group(id="g0", name="plate", color="#ff0000", voltage=10.0, face_ids=["f0"]),
    ],
    group_order=["g0"],
)

errors = geo.validate_consistency()  # [] if valid
```

## Drive the desktop app from Python

`ionforge.desktop` runs the installed IonForge desktop app without its window, as an *engine* on a library folder, and drives it from Python. It needs no extra dependencies and no network. This version speaks engine protocol 2.3: it needs IonForge desktop 0.2.0-pre.17 or later.

The SDK computes no physics. Every number of a result comes from the engine.

```python
from pathlib import Path

from ionforge.desktop import Engine, mm

library = Path("ionforge-library")  # a folder of its own for scripts
library.mkdir(exist_ok=True)

with Engine(library) as engine:  # finds the installed app, or set IONFORGE_ENGINE
    project = engine.projects.create(name="Lens study")
    model = engine.models.copy(
        template_id="tpl-einzel-lens", project_id=project.id, name="Einzel"
    )

    change = model.set_voltage("Focus Electrode", -1500.0)  # volts
    run = model.run(expected_revision=change.revision).wait(timeout=600)
    run.raise_for_status()  # raises RunFailed with the reason if it failed

    result = run.result()
    print("verdict:", result.verdict.state, result.warnings)
    summary = result.summary  # raises UnusableResult if the verdict is not usable
    print("transmission:", summary.transmission)
    if summary.spot_fwhm_gaussian_m is not None:
        print("spot FWHM (mm):", summary.spot_fwhm_gaussian_m / mm)
    for group in summary.groups:  # one entry for each beam group
        print(group.name, group.transmission, group.spot_fwhm_gaussian_m)
    run.export_field("einzel-field.npz", overwrite=True)
```

`Engine` finds the app in this order: the `executable=` argument, the `IONFORGE_ENGINE` environment variable, then the default install location (`%LOCALAPPDATA%\IonForge\ionforge-desktop.exe` on Windows, `IonForge.app` in `/Applications` or `~/Applications` on macOS, `ionforge-desktop` on `PATH` on Linux). Leaving the `with` block stops the engine: it answers every call it has read, stops its unfinished runs and exits.

- **Units.** Every value is SI: metres, seconds, volts, electronvolts, amperes. Angles are in radians. Mass is in u (`mass_u`). Every key that has a unit ends in that unit, such as `max_time_s` or `voltage_v`. The SDK converts no value. The constants `mm`, `um`, `deg` and `mrad` make a value readable: `5 * mm` is 0.005, `2 * deg` is 0.0349..., and `value / mm` reads a length in millimetres.
- **One process per library.** A library folder is open in one IonForge process at a time: the app window or one engine. A second one on the same folder raises `LibraryBusy`. Use a folder of its own for scripts; the engine refuses the app's own data folder.
- **Resources.** `engine.projects`, `engine.models`, `engine.runs` and `engine.particle_lists`. Each method calls one engine procedure. `.list()` returns one `Page` (`items`, `total`, `next_offset`), and `.list_autopaginate()` reads every page. `engine.models.list(template=True)` lists the built-in templates. Copy one with `engine.models.copy(...)` before you change or run it. `engine.call(path, input)` calls any engine procedure directly; it sends the input unchecked and returns the raw reply.
- **The protocol.** At start, the SDK checks that the app speaks protocol major 2, with a protocol minor at or above its own. Otherwise it raises `ProtocolMismatch`, and the message says which side to update. `engine.supports("<procedure>")` says whether the engine answers a procedure; check it before you call a procedure that a later minor added. `engine.get_protocol()` returns the engine's protocol file.
- **Geometry and voltages.** A geometry belongs to one model. `models.create(geometry=...)` takes a `Geometry`, a `SerializedGeometry` or the engine's geometry mapping. `model.get_geometry()` reads it, with each electrode's `voltage_v`. `model.set_geometry(geometry)` replaces it. `model.set_voltage(electrode_name, voltage_v)` changes one voltage of this model only. A run takes its voltages from the model's geometry.
- **Changing params.** `model.update(params=...)` sends a patch. The engine changes only the keys you send: an object merges key by key, a key you leave out keeps its value, and a list (such as `beam.groups`) replaces the stored list. `model.set_params(params)` replaces all of `params`. `model.run(params=...)` applies a patch to one run only; the model keeps its own `params`. `description=None` and `note=None` clear the value.
- **Two writers.** Another writer can change a model between your read and your write, for example another thread of the same script. Each model has one `revision`. It changes with the name, the description, `params` or the geometry, a voltage included. `model.update`, `model.set_params`, `model.set_geometry` and `model.set_voltage` send the revision of the snapshot. The engine then refuses a write when another writer changed the model in between: `RevisionConflict` (a `ConflictError`), and nothing was saved. Read the model again with `engine.models.get(id)`, then make the change. `model.set_voltage` updates `model.revision` to the new revision. `model.run(expected_revision=...)` and `model.check(expected_revision=...)` start or check only the model as you read it.
- **Check before a run.** `model.check()` says whether a run would start, without starting it. `check.refusal` is `None` when the run can start, else the error that `runs.start` would give. `check.checks` lists problems that do not stop the run.
- **Notices.** An update of the app can change a stored model. `model.notices` lists each change. A `removed_setting` notice stops the model from running until you dismiss it with `model.update(notices=[])`.
- **Waiting.** `run.wait(timeout=...)` wakes on the engine's run events, with a slow polling fallback. `run.raise_for_status()` raises `RunFailed` unless the run is `completed`. A failed run gives its error in `run.error`, with a `reason` such as `run.failed.time_limit`.
- **Results and the verdict.** `run.result()` returns a `Result`. `result.verdict` (`state` and `reasons`) and `result.warnings` can always be read. The numbers (`summary`, `distributions` and the rest) raise `UnusableResult` when the verdict state is not `usable` or `usable_with_warnings`; a state the SDK does not know counts as not usable. Pass `allow_unusable=True` to read them for inspection. A completed run can have a result that is not usable. The same rule applies to `n_launched` and `n_transmitted` of a `runs.list` entry and to the run exports.
- **The summary.** `summary` is an object: read `summary.transmission`, not `summary["transmission"]`. `transmission` is the fraction of launched particles that were transmitted, 0 to 1. `spot_fwhm_gaussian_m` is 2.3548200450309493 times the standard deviation of the exit positions along the spot axis. `summary.groups` has the same statistics for each beam group. A statistic with too few particles is `None`.
- **Voltages of a run.** A script cannot read the voltages a run used. `model.get_geometry()` gives the voltages the model has now. In a scan, record each voltage beside the run id when you start the run.
- **Files.** `run.list_files()` lists a run's files: `result` (JSON), `field` (the solved field as a NumPy `.npz`) and `state` (the final state of every launched particle, as a text table). `run.export_result(path)` and `run.export_field(path)` write them to a path outside the library. `run.export_particles(path, kind)` writes the particles of a run: `"final"` (the `state` table), `"exit"` (the same table with the transmitted particles only) or `"continuation"` (the transmitted particles as a particle list file, to launch in a next run). `run.export_scene(path)` and `model.export_scene(path)` write a `.glb` 3D scene. A relative path is made absolute from the current folder before the call. An existing file raises `ConflictError` unless `overwrite=True`.
- **Model files.** `model.export_file(path, include=["runs", "field"])` writes a `.ionforge` file that the app opens with **File**, **Import Model**. Without `include`, the file holds the model and its geometry only. `engine.import_model(path, project_id=...)` reads one and returns the model.
- **Types.** Replies are Pydantic models generated from the engine's protocol file. Fields the SDK does not know yet are kept in `model_extra`. All generated models are in `ionforge.desktop.types`.

### Run settings

A model keeps its run settings in `params`. The sections are `beam`, `solver`, `integrator`, `detector`, `reference_ray`, `space_charge`, `magnetic_field`, `drag`, `rf_drives` and `radial_aperture`. Every key is snake_case. A key that is not in the reference is refused before anything is sent: the SDK raises a pydantic `ValidationError` (a `ValueError`) that names it, such as `params.integrator.tmax`. [`docs/parameters.md`](docs/parameters.md) is the reference of every key.

- `params["solver"]["kind"]` is `"bem"` or `"fd"`. The geometry's `symmetry` (`axisymmetric`, `planar` or `none`) picks the form of the solver. `params["solver"]["unit_fields"] = True` solves one field per electrode, so a voltage change re-traces without a new solve.
- Space charge is off unless `params` has a `space_charge` section. To turn it on, give each beam group a current (`current_a` in an axisymmetric model, `current_a_per_m` in a planar model) and send `{"space_charge": {"model": {"kind": "mean_field"}}}`. A run whose space-charge field does not reach its tolerance is `completed`, and its result's verdict is `not_usable` with the reason `result.not_within_tolerance.space_charge`.
- Particles that reach `integrator.max_time_s` before the exit count as not transmitted, and the result has the warning `unfinished_particles`. Set `max_time_s` above the time of flight.

```python
from ionforge.desktop import mm

model = model.update(params={"integrator": {"max_time_s": 2e-6}})
model = model.update(params={"detector": {"plane_position_m": 10 * mm}})
check = model.check(expected_revision=model.revision)
if check.refusal is not None:
    print(check.refusal.reason, check.refusal.message)
```

### Build a geometry and run it

An axisymmetric model needs R-Z primitives. This builds an Einzel lens from three `RzRect` rings and runs it with the settings of the Einzel Lens template:

```python
from ionforge.desktop import Engine
from ionforge.geometry import Geometry, RzRect

geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
for name, z0, volts in [("entry", -0.011, 0.0), ("focus", -0.003, -700.0), ("exit", 0.005, 0.0)]:
    geo.add(RzRect(r=(0.005, 0.015), z=(z0, z0 + 0.005), voltage=volts, name=name))

with Engine("ionforge-library") as engine:
    project = engine.projects.create(name="Built in Python")
    template = next(
        t for t in engine.models.list_autopaginate(template=True) if t.name == "Einzel Lens"
    )
    params = dict(template.params)
    params["integrator"] = {**params["integrator"], "max_time_s": 2e-6}  # s
    model = engine.models.create(
        project_id=project.id, name="Einzel (R-Z)", geometry=geo, params=params
    )
    run = model.run().wait(timeout=600).raise_for_status()
    print(run.result().summary.transmission)
```

The engine takes no domain voltage: the SDK raises `ValueError` for a geometry whose `bounding_box_voltage` is not 0. Choose what lies past the field grid with `params["solver"]["outer_boundary"]`.

### The state table

The `state` file, and the `"final"` and `"exit"` exports of `run.export_particles`, are a comma-separated table with four `#` header lines. The third line gives the units and the fourth the column names, so a reader can check both:

```text
# ionforge-particles 1
# record: state
# units: -, -, -, -, m, m, m, m/s, m/s, m/s, s, s, s, amu, e, A
# columns: particle_id,group,termination,transmitted,x,y,z,vx,vy,vz,t,t_birth,elapsed,mass_amu,charge_number,current_a
```

- `particle_id`: the particle's number, from 0. `group`: the index of its beam group in `summary.groups`.
- `termination`: why it stopped, as text (such as `passed_detector`). `transmitted`: 1 or 0.
- `x`, `y`, `z` (m) and `vx`, `vy`, `vz` (m/s): its last position and velocity, in the 3D world frame of the result. In an axisymmetric model z is the axis, and a model point `(r, z)` is `(r, 0, z)`.
- `t`, `t_birth`, `elapsed` (s): the time of its last state, its birth time and its flight time.
- `mass_amu` (u), `charge_number` (elementary charges) and `current_a` (A; empty when its group states no current).
- A run with space charge writes version 2 of the table (`# ionforge-particles 2`), with two more columns at the end: `current_a_per_m` (A/m) and `represented_charge_c` (C).

The table keeps the column names of its format: `elapsed` is the time of flight, and `mass_amu` is the mass in u. `termination` is text, so load the table with `numpy.genfromtxt(path, delimiter=",", comments="#", dtype=str)`, not with `numpy.loadtxt`. `ParticleList` reads particle lists, not this table: it refuses a `state` file.

### Beams

The beam of a model is a list of groups. Each group has an `id`, a `name` and one source: a distribution that the engine samples, or a stored particle list. `ionforge.desktop.beam` has a builder for each kind. A builder checks its values when it is made and raises `BeamError`, which names the field.

```python
from ionforge.desktop import deg
from ionforge.desktop.beam import (
    Beam, Disk, Distribution, FixedTime, Frame, GaussianDirection,
    GaussianEnergy, Group, Separable, Species,
)

def ions(group_id: str, name: str, mass_u: float) -> Group:
    return Group(
        id=group_id,
        name=name,
        source=Distribution(
            species=Species(mass_u=mass_u, charge_number=1),
            n_particles=1000,
            frame=Frame(origin_m=[0.0, -0.015], axis=[0.0, 1.0]),  # (r, z)
            transverse=Separable(
                position=Disk(radius_m=0.5e-3),
                direction=GaussianDirection.from_fwhm_rad(2 * deg),
            ),
            energy=GaussianEnergy(center_ev=1000.0, fwhm_ev=0.5),
            time=FixedTime(value_s=0.0),
        ),
    )

beam = Beam([ions("ar", "Ar+", 39.948), ions("kr", "Kr+", 83.798)])
model = model.update(
    params={"beam": beam, "reference_ray": {"kind": "follow_group", "beam_group_id": "ar"}}
)
```

- **Frames.** An axisymmetric or planar model takes two numbers per vector, `(r, z)` or `(x, y)`. A 3D model takes three numbers and a reference direction `u`.
- **Kinds.** Position: `Point`, `Line`, `Disk`, `Rectangle`, `GaussianPosition`. Direction: `Parallel`, `GaussianDirection`, `UniformCone`. Or `Twiss` in place of both, with the emittance given by name (`emittance_rms_m_rad`, `TwissPlane.from_edge`, `TwissPlane.from_normalised`). Energy: `FixedEnergy`, `UniformEnergy`, `GaussianEnergy`. Birth time: `FixedTime`, `UniformTime`, `GaussianTime`.
- **Colors.** `Group(..., color="sky_blue")` sets the color of the group's rays and results in the app: `orange`, `sky_blue`, `green`, `yellow`, `blue`, `vermilion` or `pink`. Without it the color is automatic. The model stores it; a run does not use it.
- **Seeds.** A group made without a seed gets one that no other group of its beam uses, the same one each time the script runs.
- **A beam is sent whole.** `beam.groups` is a list, so a patch replaces every group. A partial beam such as `{"beam": {"n_particles": 100}}` is refused: the SDK raises a pydantic `ValidationError` before anything is sent. To change one group, read `model.params["beam"]["groups"]`, change it and send the list, or use `replace_group`.
- **Reference ray.** `params["reference_ray"]` places the exit plane. `{"kind": "follow_group", "beam_group_id": "ar"}` follows a group. A particle list has no axis to follow: for a list group, pin the ray with `{"kind": "fixed", "origin_m": [...], "direction": [...]}`.
- **Particle lists.** `ionforge.particles.ParticleList` reads and writes the `ionforge-particles 1` text format (one row for each particle: position, velocity, birth time, species, current), with numpy and pandas conversion. `ray_fan` builds a list of rays. `engine.particle_lists.import_file(path, name=...)` puts a list file into the library and returns `particle_list` (the library entry) and `created` (`False` when the library already has a list with the same particles; the name is then not used). `ParticleListSource(particle_list=Asset.of(entry))` launches the list from a group. `engine.particle_lists.list()` and `get(id)` read the library, and `export_file(id, path)` writes a stored list to a file. With `run.export_particles(path, "continuation")` a script launches the transmitted particles of one run in a next run. A particle list file and the `species` mapping of `import_file` keep the name `mass_amu`, in u.

Examples in [`examples/desktop/`](examples/desktop/), each a single file you can copy. Each takes the library folder as its first argument and `--engine PATH`:

- [`quickstart.py`](examples/desktop/quickstart.py): copy the Einzel Lens template, run it, and read the exported field's arrays.
- [`build_geometry.py`](examples/desktop/build_geometry.py): an Einzel lens built from `RzRect` rings, created and run.
- [`voltage_scan.py`](examples/desktop/voltage_scan.py): transmission and spot size over a list of focus voltages, written to CSV.
- [`voltage_search.py`](examples/desktop/voltage_search.py): a golden-section search for the focus voltage with the smallest spot.
- [`handle_errors.py`](examples/desktop/handle_errors.py): `LibraryBusy`, a timed-out wait and `cancel`, `RunFailed`, and a refused export.
- [`two_species.py`](examples/desktop/two_species.py): a beam of two ion species built with the beam builders, the result of each group, and the final state table.
- [`particle_list_round_trip.py`](examples/desktop/particle_list_round_trip.py): a ray fan written to a particle list file, imported and launched, then the transmitted particles of that run exported, imported and launched in a second run.

### Errors

Errors from the engine or the process are subclasses of `EngineError`. Input that does not fit the protocol (for example a group with `n_particles: 0`) raises `ValueError` before anything is sent: a pydantic `ValidationError`, which is a `ValueError`.

| Exception | When |
|---|---|
| `EngineNotFound` | No app executable was found. |
| `EngineExited` | The engine exited, or refused to start; has `exit_code` and `stderr_tail`. |
| `LibraryBusy` | The library is open in another IonForge process (an `EngineExited`). |
| `ProtocolMismatch` | The app speaks another protocol major, or a protocol minor below the SDK's. The message says which side to update. |
| `ProtocolError` | The engine sent a reply that does not match this SDK's protocol file; has `procedure` and `reason`. |
| `EngineTimeout` | A call or a wait passed its timeout (also a `TimeoutError`). |
| `RunFailed` | `raise_for_status()` or `result()` on a run that is not `completed`; has `status`, `error` and `reason`. |
| `UnusableResult` | The numbers of a result were read, and its verdict is not usable; has `state`, `reasons` and `warnings`. |
| `EngineCallError` | The engine answered with an error; has `procedure`, `code`, `reason`, `message`, `hint`, `path`, `data` and `also`. Subclasses by code: `InvalidError`, `NotFoundError`, `ConflictError`, `ForbiddenError`, `InternalError`. |
| `RevisionConflict` | A `ConflictError`: another writer changed the model since it was read, so the write saved nothing. Read it again, then make the change. |
| `ResultNotRequested`, `ResultDeleted`, `ResultMissing` | A `ConflictError`: a completed run has no result to read. |

Branch on the class and on `reason`, not on `message`: the message is for a person and can change. `error.matches("run.wrong_state")` matches a reason and its children, by whole dot segment. `path` is the input key the error is about.

```python
from ionforge.desktop import ConflictError

try:
    run.export_result("result.json")
except ConflictError as exc:
    if exc.matches("path.exists"):
        run.export_result("result.json", overwrite=True)
    else:
        raise
```

Limits:

- This version of `ionforge.desktop` needs IonForge desktop 0.2.0-pre.17 or later. For 0.2.0-pre.15 to 0.2.0-pre.16, install `ionforge` 0.11.0. For 0.2.0-pre.12 to 0.2.0-pre.14, install `ionforge` 0.10.0. For 0.2.0-pre.11, install `ionforge` 0.9.1.
- The engine protocol is not stable yet: when you update the app, check that the SDK supports it.
- The desktop app must be installed; the SDK does not download or install it.
- Built-in templates are read-only: copy one with `models.copy` before you change or run it.
- One process per library: the app must not have the same library folder open while a script uses it.
- A script cannot read the voltages a run used, its log or its input record.
- On macOS and Linux, if the engine crashes, is killed or has to be terminated, the processes it started are stopped too. On Windows, terminating the engine ends it at once, and the app ends its own solver processes when the engine process ends.
- Each engine reply is one line in memory; a very large reply needs as much memory as its size.

## Agent skill

`skills/ionforge/SKILL.md` is a skill for AI coding agents. It tells an agent how to find the app's command line tool, build geometry with this SDK, and run, sweep and compare simulations. Copy the `skills/ionforge` folder into the skills folder of your agent (for Claude Code: `~/.claude/skills/`).

## Development

```bash
uv sync --extra dev
uv run pytest
uv run ruff check .
uv run ty check
```

If you use an AI coding assistant (Claude Code, Cursor, etc.), see [`AGENTS.md`](AGENTS.md) for a concise, machine-readable orientation to the SDK's layout and conventions.

See [`RELEASING.md`](RELEASING.md) for how versions are cut and published to PyPI.
