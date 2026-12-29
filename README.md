# IonForge

Open-source charged particle optics toolkit.

The SDK provides parametric geometry primitives for building simulation meshes, Pydantic v2 serialization models, STL mesh import/export with quality metrics, a client for the IonForge cloud API, and a module that drives the IonForge desktop app from Python.

## Installation

```bash
uv add ionforge
```

To drive the desktop app, install the SDK version made for your app version. For the desktop app 0.2.0-pre.11:

```bash
pip install "ionforge==0.9.0"
```

Then go to [Drive the desktop app from Python](#drive-the-desktop-app-from-python).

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

Primitives extrude along the z axis (the optical axis) and are centred on it in x/y; lengths and positions are in metres. The axes, origin, and bounding-box conventions are documented in [`docs/parameters.md`](docs/parameters.md#axes-origin-and-the-bounding-box).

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

- [`examples/viz_matplotlib.py`](examples/viz_matplotlib.py) — static 3-D plot (no extra deps)
- [`examples/viz_plotly.py`](examples/viz_plotly.py) — interactive HTML widget
- [`examples/viz_pyvista.py`](examples/viz_pyvista.py) — full VTK 3-D window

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

## API client

The SDK ships an optional client for the IonForge cloud API. Install it with the `client` extra:

```bash
uv add "ionforge[client]"
```

Authenticate with an API key. The client reads `IONFORGE_API_KEY` from the environment (or pass `api_key=` explicitly), and an optional `IONFORGE_BASE_URL` overrides the API endpoint:

```bash
export IONFORGE_API_KEY="ifk_..."
```

The workflow is geometry -> model -> run. Build a geometry locally, upload it, launch a simulation run, and pull down the results:

```python
from ionforge.client import IonForge
from ionforge.geometry import Geometry, Cylinder

with IonForge() as client:  # reads IONFORGE_API_KEY
    project = client.projects.create(name="Einzel lens study")

    geo = Geometry(bounding_box=(0.1, 0.1, 0.2))
    geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube"))
    geometry = client.upload_geometry(project.id, "lens-v1", geo)

    # Creates a model, launches a run, and waits for it to finish
    run = client.run_simulation(
        project_id=project.id,
        name="baseline",
        geometry_id=geometry.id,
    )

    paths = client.download_results(run.id, output_dir="results/")
```

An `AsyncIonForge` client with the same surface is available for asyncio code.

### Analysing results with pandas

Install the `pandas` extra (`uv add "ionforge[pandas]"`) to pull sweep and run results straight into a DataFrame for analysis and plotting. Sweep results give one row per point, with each swept parameter flattened to its own `param.`-prefixed dot-path column (`param.beam.E_nominal`) alongside the objective and per-point status:

```python
with IonForge() as client:
    # One row per sweep point; auto-paginates across result cursors.
    results = client.sweeps.list_results(sweep.id, mode="full")
    df = results.to_dataframe()

    # e.g. transmission vs beam energy
    df.plot.scatter(x="param.beam.E_nominal", y="summary.transmission")

    # A tabular view of every run in a project
    runs_df = client.runs.to_dataframe(project_id=project.id)
```

In `full` mode, per-point result-summary metrics appear as `summary.*` columns; `table` mode returns just the objective and status. Pass `max_rows=` to cap large pulls.

Downloaded result files parse into numpy arrays and DataFrames with `load_result`. Each result file carries the scalar run metrics (transmission, energy resolution, point spread), the per-particle exit and input arrays, and -- when the run stored them -- per-particle trajectories:

```python
from ionforge.client import IonForge, load_result

with IonForge() as client:
    paths = client.download_results(run.id, output_dir="results/")
    data = load_result(paths[0])

    if data.summary.transmission is not None:
        print(f"transmission: {data.summary.transmission:.1%}")
    eres = data.summary.energy_resolution
    if eres is not None and eres.fwhm_eV is not None:
        print(f"energy resolution FWHM: {eres.fwhm_eV:.3f} eV")

    # Per-particle numbers as numpy arrays.
    exit_energy_spread = data.exit_energies.std()

    # Stable per-particle frames: one row per launched particle, and one row
    # per transmitted particle. Their shapes don't flip when particles are lost.
    particles = data.particles_dataframe()  # column: input_energy
    exits = data.exits_dataframe()  # columns: exit_energy, exit_position

    # The energy-transmission curve, when present.
    curve = data.transmission_curve_dataframe()
```

`client.load_results(run.id, output_dir="results/")` downloads and parses in one call, returning a `RunResultData` per file.

Cloud simulation runs are configured with `ModelParams` (beam, solver, integrator, and more). Every field, with its units, defaults, and conventions, is documented in [`docs/parameters.md`](docs/parameters.md). Those names are for the cloud API only. The desktop app uses other run settings, and refuses the cloud names: see [Run settings](#run-settings).

See [`examples/run_simulation.py`](examples/run_simulation.py) for a complete, runnable end-to-end workflow that builds an einzel lens, uploads it, runs a simulation, and downloads the results.

## Drive the desktop app from Python

`ionforge.desktop` runs the installed IonForge desktop app without its window, as an *engine* on a library folder, and drives it from Python. It needs no extra dependencies and no network.

```python
from pathlib import Path

from ionforge.desktop import Engine

library = Path("ionforge-library")  # a folder of its own for scripts
library.mkdir(exist_ok=True)

with Engine(library) as engine:  # finds the installed app, or set IONFORGE_ENGINE
    project = engine.projects.create(name="Lens study")
    template = next(
        t for t in engine.models.list_templates() if t.name == "Einzel Lens"
    )
    model = engine.models.clone(
        template_id=template.id, project_id=project.id, name="Einzel"
    )

    model.set_voltage("Focus Electrode", -1500.0)  # volts
    run = model.run().wait(timeout=600)
    run.raise_for_status()  # raises RunFailed with the reason if it failed

    summary = run.result().summary
    print("transmission:", summary.transmission)
    for group in summary.groups:  # one entry for each beam group
        print(group.name, group.transmission, group.spot_fwhm_m)
    run.export_result_file("field", "einzel-field.npz", overwrite=True)
```

`Engine` finds the app in this order: the `executable=` argument, the `IONFORGE_ENGINE` environment variable, then the default install location (`%LOCALAPPDATA%\IonForge\ionforge-desktop.exe` on Windows, `IonForge.app` in `/Applications` or `~/Applications` on macOS, `ionforge-desktop` on `PATH` on Linux). Leaving the `with` block stops the engine: it answers every call it has read, stops its unfinished runs (they are marked interrupted) and exits.

- **One process per library.** A library folder is open in one IonForge process at a time: the app window or one engine. A second one on the same folder raises `LibraryBusy`. Use a folder of its own for scripts; the engine refuses the app's own data folder.
- **Resources.** `engine.projects`, `engine.geometries`, `engine.models`, `engine.runs` and `engine.particle_lists` use the same method names as the cloud client (`create`, `list`, `get`, `update`, `delete`, `clone`, `list_templates`). `engine.call(path, input)` calls any engine procedure directly; it sends the input unchecked.
- **Files.** `run.result_files()` lists a run's files: `result` (JSON), `field` (the solved field as a NumPy `.npz`) and `state` (the final state of every launched particle, as a text table). `run.export_result_file(name, path)` writes one to a path outside the library; `run.export_particles(path, kind)` writes the particles of a run: `"final"` (the `state` table), `"transmitted"` (the same table with the transmitted particles only) or `"continuation"` (the transmitted particles as a particle list file, to launch in a next run). A relative path is made absolute from the current folder before the call; an existing file raises `ConflictError` unless `overwrite=True`. `model.export(path)` writes a `.ionforge` file that the app opens with **File**, **Import Model**; `engine.import_model(path, project_id=...)` reads one.
- **Voltages.** `model.set_voltage(group, volts)` changes the geometry, which every model that uses that geometry shares. A model made with `models.clone` gets its own copy of the geometry.
- **Two writers.** Another writer can change a model or geometry between your read and your write, for example another thread of the same script. Each model and geometry has a `revision`. `model.update(...)` sends the revision of the snapshot it is called on, and `model.set_voltage` sends the revision of the geometry it read, so the engine refuses a write when another writer changed the item in between: `RevisionConflict` (a `ConflictError`), and nothing was saved. Read the item again, then make the change. `force=True` skips the check, so the last write wins. `engine.models.update(id, ...)` and `engine.geometries.update(id, ...)` check only when you pass `expected_revision=`. The model `revision` changes with its name, description, params or geometry id; a change of the geometry's data, such as a voltage, changes the geometry `revision`.
- **Changing params.** `model.update(params=...)` replaces the model's whole `params`: a section you leave out is removed, and a field you leave out gets its default. Send `{**model.params, "<section>": ...}`. `model.run(params=...)` changes one run only: each value you send replaces the model's value, and the rest stays.
- **Waiting.** `run.wait(timeout=...)` wakes on the engine's run events, with a slow polling fallback. A failed run gives its reason in `run.error_message`.
- **Results.** `run.result().summary` has the statistics of all particles (`transmission`, `spot_fwhm_m`, `exit_energy_mean_ev`, ...) and `summary.groups`, the same statistics for each beam group. `summary` is an object: read `summary.transmission`, not `summary["transmission"]`. `transmission` is the fraction of launched particles that were transmitted, 0 to 1. Lengths are in m and energies in eV. `run.result().distributions` has the histograms, also for each group. A statistic with too few samples is `None`. A width named FWHM is 2.3548200450309493 times the standard deviation.
- **Types.** Replies are Pydantic models generated from the engine's protocol file; fields the SDK does not know yet are kept in `model_extra`. All generated models are in `ionforge.desktop.types`.

### Run settings

A model's `params` holds its run settings: `beam`, `solver`, `integrator`, `ensemble`, `spaceCharge`, `magneticField`, `callbacks` and others. Three names are camelCase (`spaceCharge`, `magneticField`, `symmetry.mirrorMode`); every other key is snake_case. A key that ends in a unit is in that unit (`value_ev`, `current_a`, `t_s`); other lengths are in m and times in s. The engine refuses a key it does not know and names it, such as `Unknown key: params.integrator.tmax`. The desktop app's scripting guide (`scripting.md`, beside each app release) lists every key, the space-charge and outer-boundary settings, and the engine's error messages.

Space charge is off unless `params` has a `spaceCharge` section. To turn it on, give each beam group a current (`current_a` in an axisymmetric model, `current_a_per_m` in a planar model) and run with `{"spaceCharge": {"model": {"kind": "mean_field"}}}`. In an axisymmetric model the current-bearing source must be round about the z axis (on the axis along z, or `revolve=True`), at least 5 radial grid cells wide, and have `FixedTime`. The outcome is in the run's result: `engine.runs.results(run.id).list().items[0].space_charge` is `None`, or has `status` `within_tolerance` or `not_within_tolerance` and a `reason`. A `not_within_tolerance` result is a diagnostic: `run.result()` raises `RunFailed` for it.

### The state table

The `state` file, and the `"final"` and `"transmitted"` exports of `run.export_particles`, are a comma-separated table with four `#` header lines. The third line gives the units and the fourth the column names, so a reader can check both:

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
- `mass_amu`, `charge_number` (elementary charges) and `current_a` (A; empty when its group states no current).

`termination` is text, so load the table with `numpy.genfromtxt(path, delimiter=",", comments="#", dtype=str)`, not with `numpy.loadtxt`. `ParticleList` reads particle lists, not this table: it refuses a `state` file.

### Beams

The beam of a model is a list of groups. Each group has an `id`, a `name` and one source: a distribution that the app samples, or a stored particle list. `ionforge.desktop.beam` has a builder for each kind; a builder checks its values when it is made and raises `BeamError`, which names the field.

```python
from ionforge.desktop.beam import (
    Beam, Disk, Distribution, FixedTime, Frame, GaussianDirection,
    GaussianEnergy, Group, Separable, Species,
)

def ions(group_id: str, name: str, mass_amu: float) -> Group:
    return Group(
        id=group_id,
        name=name,
        source=Distribution(
            species=Species(mass_amu=mass_amu, charge_number=1),
            n_particles=1000,
            frame=Frame(origin=[0.0, -0.015], axis=[0.0, 1.0]),  # (r, z), m
            transverse=Separable(
                position=Disk(radius=0.5e-3),  # m
                direction=GaussianDirection.from_fwhm_deg(2.0),
            ),
            energy=GaussianEnergy(centre_ev=1000.0, fwhm_ev=0.5),
            time=FixedTime(t_s=0.0),
        ),
    )

beam = Beam([ions("ar", "Ar+", 39.948), ions("kr", "Kr+", 83.798)])
model = model.update(params={**model.params, "beam": beam})
```

- **Units.** SI: lengths in m, times in s, currents in A. Energies are in eV and masses in atomic mass units.
- **Frames.** An axisymmetric or planar model takes two numbers per vector, `(r, z)` or `(x, y)`. A 3D model takes three numbers and a reference direction `u`.
- **Kinds.** Position: `Point`, `Line`, `Disk`, `Rectangle`, `GaussianPosition`. Direction: `Parallel`, `GaussianDirection`, `UniformCone`. Or `Twiss` in place of both, with the emittance given by name (`emittance_rms`, `TwissPlane.from_edge`, `TwissPlane.from_normalised`). Energy: `FixedEnergy`, `UniformEnergy`, `GaussianEnergy`. Birth time: `FixedTime`, `UniformTime`, `GaussianTime`.
- **Colours.** `Group(..., colour="sky_blue")` sets the colour of the group's rays and results in the app: `orange`, `sky_blue`, `green`, `yellow`, `blue`, `vermilion` or `pink`. Without it the colour is automatic, from the group's place in the beam. The model stores it; a run does not use it.
- **Seeds.** A group made without a seed gets one that no other group of its beam uses, the same one each time the script runs.
- **A beam is sent whole.** `models.update` and a run override (`model.run(params={"beam": ...})`) replace every group. The engine refuses a partial beam such as `{"beam": {"n_particles": 100}}`. To change one group, read `model.params["beam"]["groups"]`, change it and send the list, or use `replace_group`.
- **Reference ray.** `params["ensemble"]["reference_ray"]` places the exit plane. `{"mode": "follow_group", "group_id": "ar"}` follows a group; a beam that removes the followed group needs a new reference ray in the same call. A particle list has no axis to follow: for a list group, pin the ray with `{"mode": "fixed", "origin": [...], "direction": [...]}`.
- **Particle lists.** `ionforge.particles.ParticleList` reads and writes the `ionforge-particles 1` text format (one row for each particle: position, velocity, birth time, species, current), with numpy and pandas conversion; `ray_fan` builds a list of rays. `engine.particle_lists.import_file(path, name=...)` puts a list file into the library and returns `list` (the library entry) and `created` (`False` when the library already has a list with the same particles; the name is then not used). `ParticleListSource(asset=Asset.of(entry))` launches the list from a group. `engine.particle_lists.list()` and `get(id)` read the library, and `export_file(id, path)` writes a stored list to a file. With `run.export_particles(path, "continuation")` a script launches the transmitted particles of one run in a next run.
- **List names.** The app refuses a list name with a space at either end, a control character, a path separator or an invisible format character. The SDK does not check the name: the app's refusal is a `BadRequestError` with the app's message.

Examples in [`examples/desktop/`](examples/desktop/), each a single file you can copy. Each takes the library folder as its first argument and `--engine PATH`:

- [`quickstart.py`](examples/desktop/quickstart.py): the flow above, plus the exported field's arrays.
- [`build_geometry.py`](examples/desktop/build_geometry.py): an Einzel lens built from `RzRect` rings, created and run.
- [`voltage_scan.py`](examples/desktop/voltage_scan.py): transmission and spot size over a list of focus voltages, written to CSV.
- [`voltage_search.py`](examples/desktop/voltage_search.py): a golden-section search for the focus voltage with the smallest spot.
- [`handle_errors.py`](examples/desktop/handle_errors.py): `LibraryBusy`, a timed-out wait and `cancel`, `RunFailed`, and a refused export.
- [`two_species.py`](examples/desktop/two_species.py): a beam of two ion species built with the beam builders, the result of each group, and the final state table.
- [`particle_list_round_trip.py`](examples/desktop/particle_list_round_trip.py): a ray fan written to a particle list file, imported and launched, then the transmitted particles of that run exported, imported and launched in a second run.

Errors from the engine or the process are subclasses of `EngineError`. Input that does not fit the protocol (for example a group with `n_particles: 0`) raises `ValueError` before anything is sent: a pydantic `ValidationError`, which is a `ValueError`.

| Exception | When |
|---|---|
| `EngineNotFound` | No app executable was found. |
| `EngineExited` | The engine exited, or refused to start; has `exit_code` and `stderr_tail`. |
| `LibraryBusy` | The library is open in another IonForge process (an `EngineExited`). |
| `ProtocolMismatch` | The app speaks a protocol number this SDK does not support, or was built from another protocol file. The message says which side to update. |
| `ProtocolError` | The engine sent a reply that does not match this SDK's protocol file; has `path` and `reason`. |
| `EngineTimeout` | A call or a wait passed its timeout (also a `TimeoutError`). |
| `RunFailed` | `raise_for_status()` or `result()` on a run that did not complete, a run that ended `not_within_tolerance` included. |
| `EngineCallError` | The engine answered with an error; has `code`, `status`, `message`, `data`. Subclasses: `BadRequestError`, `ForbiddenError`, `NotFoundError`, `ConflictError`, `InternalServerError`. |
| `RevisionConflict` | A `ConflictError`: another writer changed the model or geometry since it was read, so the write saved nothing. Read it again, then make the change. |

Limits:

- This version of `ionforge.desktop` needs the IonForge desktop app 0.2.0-pre.11; earlier builds of the app are refused. An SDK release matches one engine protocol file: at start, the SDK compares the protocol number (1) and the SHA-256 of the app's protocol file with its own, and raises `ProtocolMismatch` on a difference.
- The engine protocol is not stable yet: when you update the app, update the SDK too.
- The desktop app must be installed; the SDK does not download or install it.
- Built-in templates are read-only: clone one with `models.clone` before you change or run it.
- One process per library: the app must not have the same library folder open while a script uses it.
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
