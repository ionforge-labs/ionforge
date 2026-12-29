"""A stand-in for the desktop app's engine mode, for the SDK's tests.

Run as ``python fake_engine.py --engine --library <folder>``. It speaks the
newline-delimited JSON protocol of the vendored protocol file with invented,
schema-valid data, and keeps its library in memory. Standard library only.

Behaviour is set by the ``FAKE_ENGINE`` environment variable, a comma list of
``flag`` or ``flag=value`` items:

- ``protocol=N``: report protocol N in ``engine.hello``.
- ``no-hash``: leave ``protocolSha256`` out of ``engine.hello``.
- ``hash=HEX``: report HEX as ``protocolSha256``.
- ``hello-file=PATH``: answer ``engine.hello`` with the JSON value in PATH.
- ``busy``: refuse to start because the library is open elsewhere (exit 2).
- ``refuse``: refuse to start for another reason (exit 2).
- ``unclean``: exit 3 after stdin closes.
- ``ignore-eof``: keep running after stdin closes.
- ``ignore-term``: ignore SIGTERM (POSIX).
- ``lists``: start with two particle lists in the library.
- ``no-events``: send no ``run://updated`` events.
- ``run-seconds=S``: how long a run stays ``running`` (default 0.2 s plus
  0.1 ms per particle).
- ``run-fails``: runs end ``failed``.
- ``flood``: write 2,000 stderr lines and 200 events before each reply.
- ``bom``: start the first stdout line with a UTF-8 byte order mark.
- ``bad-reply=PATH``: answer procedure PATH with a value that breaks its
  output schema.
- ``transcript=PATH``: append each request (``{"in": ...}``) and each stdout
  line (``{"out": ...}``) to PATH as JSON lines.

Extra procedures for tests: ``fake.echo`` (returns its input),
``fake.sleep`` (``{"seconds", "value"}``), ``fake.big`` (``{"chars"}``),
``fake.error`` (``{"code", "message", "data"}``), ``fake.crash`` (exits 3
without a reply), ``fake.noise`` (writes a line that is not JSON and a reply
with a null id, then answers), ``fake.stats`` (calls per path),
``fake.spawn`` (starts a long-lived child process and returns its pid).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema_check import undeclared_keys  # noqa: E402

PROTOCOL_FILE = (
    Path(__file__).resolve().parents[2]
    / "src/ionforge/desktop/_protocol/engine-protocol.json"
)
PROTOCOL_BYTES = PROTOCOL_FILE.read_bytes()
SPEC = json.loads(PROTOCOL_BYTES)
STATUS = SPEC["errorCodes"]
EXIT = SPEC["exitCodes"]
TEMPLATE_ID = "template-einzel"
# The engine's words for a stale expectedRevision.
MODEL_CHANGED = (
    "The model was changed by another writer since it was read. "
    "Read it again, then make the change. The save wrote nothing."
)
GEOMETRY_CHANGED = (
    "The geometry of the model was changed by another writer. The save wrote nothing."
)
FWHM_PER_SIGMA = 2.3548200450309493


def _flags() -> dict[str, str]:
    out: dict[str, str] = {}
    for item in os.environ.get("FAKE_ENGINE", "").split(","):
        if item:
            key, _, value = item.partition("=")
            out[key] = value
    return out


FLAGS = _flags()
LIBRARY: str | None = None


def now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class Fail(Exception):
    def __init__(self, code: str, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class Out:
    """Writes whole lines to stdout and stderr, one thread at a time."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.transcript = FLAGS.get("transcript")
        self.first = True

    def line(self, obj: Any) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n"
        with self.lock:
            if self.first and "bom" in FLAGS:
                data = b"\xef\xbb\xbf" + data
            self.first = False
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
            self.record("out", obj)

    def record(self, kind: str, obj: Any) -> None:
        """Append ``{kind: obj}`` to the transcript file, if one is set."""
        if self.transcript:
            entry = json.dumps({kind: obj}, ensure_ascii=False) + "\n"
            with open(self.transcript, "ab") as f:
                f.write(entry.encode("utf-8"))

    def raw(self, data: bytes) -> None:
        with self.lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def err(self, text: str) -> None:
        sys.stderr.buffer.write(text.encode("utf-8") + b"\n")
        sys.stderr.buffer.flush()

    def event(self, name: str, payload: Any) -> None:
        self.line({"event": name, "payload": payload})


OUT = Out()


def geometry_data() -> dict[str, Any]:
    vertices = [
        {"id": f"v{i}", "position": [x, y, 0.0]}
        for i, (x, y) in enumerate(
            [(0.005, -0.011), (0.015, -0.011), (0.005, -0.003), (0.015, -0.003)]
            + [(0.005, 0.005), (0.015, 0.005)]
        )
    ]
    edges = [
        {"id": f"e{i}", "v0": f"v{2 * i}", "v1": f"v{2 * i + 1}", "faceIds": []}
        for i in range(3)
    ]
    groups = [
        {
            "id": f"g-{key}",
            "name": f"{key.title()} Electrode",
            "color": "#888888",
            "voltage": volts,
            "faceIds": [],
            "edgeIds": [edge],
        }
        for key, volts, edge in [
            ("entry", 0.0, "e0"),
            ("focus", -2000.0, "e1"),
            ("exit", 0.0, "e2"),
        ]
    ]
    return {
        "version": 1,
        "units": "m",
        "symmetry": "axisymmetric",
        "vertices": vertices,
        "edges": edges,
        "faces": [],
        "boundingBox": {"size": [0.04, 0.04, 0.06], "voltage": 0.0},
        "groups": groups,
        "groupOrder": ["g-entry", "g-focus", "g-exit"],
    }


def template_group() -> dict[str, Any]:
    """The one group of the template: argon ions from a point on the axis."""
    return {
        "id": "beam",
        "name": "Beam",
        "enabled": True,
        "source": {
            "kind": "distribution",
            "species": {"mass_amu": 39.948, "charge_number": 1},
            "n_particles": 50,
            "seed": 42,
            "frame": {"origin": [0.0, -0.015], "axis": [0.0, 1.0]},
            "revolve": False,
            "transverse": {
                "kind": "separable",
                "position": {"kind": "point"},
                "direction": {"kind": "gaussian", "sigma_slope": 0.0148},
            },
            "energy": {"kind": "fixed", "value_ev": 1000.0},
            "time": {"kind": "fixed", "t_s": 0.0},
        },
    }


LIST_HEAD = (
    "# ionforge-particles 1\n"
    "# record: source\n"
    "# units: m, m/s, s, amu, e, A\n"
    "# columns: x,y,z,vx,vy,vz,t,mass_amu,charge_number,current_a\n"
)


def list_file(rows: list[str]) -> bytes:
    """A particle list file with the given rows."""
    return (LIST_HEAD + "".join(row + "\n" for row in rows)).encode("utf-8")


def particle_list(name: str, rows: int, stamp: str) -> dict[str, Any]:
    """An invented entry of the library's particle lists."""
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return {
        "id": "lst-" + digest[:12],
        "name": name,
        "sha256": digest,
        "nParticles": rows,
        "byteSize": 120 + 80 * rows,
        "createdAt": stamp,
        "origin": name.lower().replace(" ", "-") + ".ifp.csv",
    }


def list_refusal(message: str, code: str, **fields: Any) -> Fail:
    return Fail("BAD_REQUEST", message, {"particleList": {"code": code} | fields})


def read_list(path: str, species: Any) -> list[str]:
    """The rows of a particle list file, each with its species columns.

    Refuses a small part of what the engine refuses, in the engine's shape.
    """
    if not os.path.isabs(path):
        raise Fail("BAD_REQUEST", f"The path must be absolute: {path}")
    if LIBRARY and Path(os.path.realpath(path)).is_relative_to(
        os.path.realpath(LIBRARY)
    ):
        raise Fail("BAD_REQUEST", f"{path} is inside the library folder")
    if not os.path.exists(path):
        raise Fail("BAD_REQUEST", f"No file at {path}")
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        raise list_refusal(f"cannot read {path}", "unreadable") from None
    if not lines or lines[0] != "# ionforge-particles 1":
        raise list_refusal(
            "line 1, header: not a particle list", "bad_format", line=1, part="header"
        )
    if "# record: state" in lines[:4]:
        raise list_refusal(
            "line 2, record: a state table is not a particle list",
            "state_record",
            line=2,
            part="record",
        )
    columns = next(
        (x.split(":", 1)[1].strip().split(",") for x in lines if "# columns:" in x), []
    )
    in_file = "mass_amu" in columns
    if in_file and species is not None:
        raise list_refusal(
            "species: the file states its own species",
            "species_in_file",
            part="species",
        )
    if not in_file and species is None:
        raise list_refusal(
            "species: the file has no species columns",
            "species_missing",
            part="species",
        )
    rows = [x for x in lines if x and not x.startswith("#")]
    if not in_file:
        tail = f",{species['mass_amu']},{species['charge_number']},"
        rows = [row + tail for row in rows]
    if not rows:
        raise list_refusal("rows: the list has no particle", "empty_list", part="rows")
    for number, row in enumerate(rows, 5):
        if row.count(",") != 9:
            raise list_refusal(
                f"line {number}, fields: expected 10 values",
                "bad_value",
                line=number,
                part="fields",
            )
    return rows


def check_list_name(name: str) -> None:
    separators = "/\\"
    if (
        not name
        or name != name.strip()
        or any(ord(c) < 32 or c in separators for c in name)
    ):
        raise Fail(
            "BAD_REQUEST",
            "name: expected one line of text with no space at either end, "
            'no control character, "/" or "\\"',
        )


class Library:
    """The fake's in-memory library."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.projects: dict[str, dict[str, Any]] = {}
        self.geometries: dict[str, dict[str, Any]] = {}
        self.models: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.lists: dict[str, dict[str, Any]] = {}
        self.list_files: dict[str, bytes] = {}
        self.calls: dict[str, int] = {}
        self.seq = 0
        stamp = now()
        if "lists" in FLAGS:
            for name, rows in (("Ray fan", 11), ("Measured beam", 2000)):
                entry = particle_list(name, rows, stamp)
                self.lists[entry["id"]] = entry
                self.list_files[entry["id"]] = list_file(
                    [f"0,0,-1.5e-2,{k},0,6.9e4,0,3.9948e1,1," for k in range(rows)]
                )
        self.geometries["geo-template"] = self.new_geometry(
            "Einzel Lens", None, geometry_data(), stamp
        )
        self.models[TEMPLATE_ID] = {
            "id": TEMPLATE_ID,
            "projectId": None,
            "name": "Einzel Lens",
            "description": "Three-element electrostatic lens.",
            "simulatorType": "ion_optics",
            "geometryId": "geo-template",
            "params": {
                "beam": {"groups": [template_group()]},
                "ensemble": {
                    "reference_ray": {"mode": "follow_group", "group_id": "beam"}
                },
                "integrator": {"dt_init": 1e-12, "t_max": 5e-7, "max_steps": 50000},
            },
            "isTemplate": True,
            "createdAt": stamp,
            "updatedAt": stamp,
        }

    @staticmethod
    def new_geometry(
        name: str, project_id: str | None, data: dict[str, Any], stamp: str
    ) -> dict[str, Any]:
        return {
            "id": "geo-" + uuid.uuid4().hex[:12],
            "projectId": project_id,
            "name": name,
            "description": None,
            "data": data,
            "createdAt": stamp,
            "updatedAt": stamp,
        }

    # -- Shapes --------------------------------------------------------------

    def project_out(self, p: dict[str, Any], counts: bool = False) -> dict[str, Any]:
        out = {k: p[k] for k in ("id", "name", "description", "createdAt", "updatedAt")}
        if counts:
            out["modelCount"] = sum(
                1 for m in self.models.values() if m["projectId"] == p["id"]
            )
            out["geometryCount"] = sum(
                1 for g in self.geometries.values() if g["projectId"] == p["id"]
            )
        return out

    def geometry_out(self, g: dict[str, Any], data: bool = False) -> dict[str, Any]:
        out = {
            "id": g["id"],
            "projectId": g["projectId"],
            "name": g["name"],
            "description": g["description"],
            "revision": revision_of(g["data"]),
            "sizeBytes": len(json.dumps(g["data"])),
            "vertexCount": len(g["data"]["vertices"]),
            "faceCount": len(g["data"]["faces"]),
            "groupCount": len(g["data"]["groups"]),
            "nullVoltageGroups": [
                x["id"] for x in g["data"]["groups"] if x["voltage"] is None
            ],
            "createdAt": g["createdAt"],
            "updatedAt": g["updatedAt"],
            "futureField": "ignored by older SDKs",
        }
        if data:
            out["geometryData"] = g["data"]
        return out

    def model_out(self, m: dict[str, Any], counts: bool = False) -> dict[str, Any]:
        out = dict(m)
        out["revision"] = model_revision(m)
        if counts:
            runs = [r for r in self.runs.values() if r["modelId"] == m["id"]]
            out["runCount"] = len(runs)
            out["latestRunStatus"] = runs[-1]["status"] if runs else None
            out["latestRunWarningSummary"] = None
        return out

    def run_out(self, r: dict[str, Any], shape: str = "run") -> dict[str, Any]:
        keys = [
            "id",
            "modelId",
            "seq",
            "status",
            "simulatorType",
            "geometryId",
            "params",
            "kind",
            "errorMessage",
            "errorCode",
            "createdAt",
            "startedAt",
            "completedAt",
            "filesDeletedAt",
            "mechanics",
            "solverCommit",
            "appVersion",
            "parentRunId",
            "note",
        ]
        out = {k: r[k] for k in keys}
        if shape in ("detail", "entry", "item"):
            out["warningSummary"] = None
        if shape == "detail":
            out["trajectoryLimit"] = None
            out["geometryEdited"] = None
        if shape in ("entry", "item"):
            done = r["status"] == "completed"
            out["transmission"] = {"transmitted": 41, "launched": 50} if done else None
            out["changes"] = None
        if shape == "entry":
            out["modelName"] = self.models[r["modelId"]]["name"]
        return out

    def get(self, table: dict[str, Any], kind: str, item_id: Any) -> dict[str, Any]:
        if not isinstance(item_id, str) or item_id not in table:
            raise Fail("NOT_FOUND", f"{kind} {item_id!r} not found")
        return table[item_id]


LIB = Library()


def revision_of(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]


def model_revision(m: dict[str, Any]) -> str:
    return revision_of([m[k] for k in ("name", "description", "geometryId", "params")])


def at_revision(inp: dict[str, Any], revision: str, message: str) -> None:
    expected = inp.get("expectedRevision")
    if expected is not None and expected != revision:
        raise Fail("CONFLICT", message)


def page(items: list[Any], inp: dict[str, Any], default_limit: int = 25) -> Any:
    limit = inp.get("limit", default_limit)
    offset = inp.get("offset", 0)
    if not isinstance(limit, int) or not 1 <= limit <= 100:
        raise Fail("BAD_REQUEST", "limit must be between 1 and 100")
    return {"items": items[offset : offset + limit], "total": len(items)}


def need_str(inp: dict[str, Any], key: str) -> str:
    value = inp.get(key)
    if not isinstance(value, str) or not value:
        raise Fail("BAD_REQUEST", f"{key} is required")
    return value


def dest_path(inp: dict[str, Any], taken: dict[str, Any] | None = None) -> Path:
    path = need_str(inp, "path")
    if not os.path.isabs(path):
        raise Fail("BAD_REQUEST", f"The path must be absolute: {path}")
    dest = Path(path)
    if LIBRARY and Path(os.path.realpath(dest)).is_relative_to(
        os.path.realpath(LIBRARY)
    ):
        raise Fail("BAD_REQUEST", f"{path} is inside the library folder")
    if not dest.parent.is_dir():
        raise Fail("BAD_REQUEST", "the folder of path does not exist")
    if dest.exists() and not inp.get("overwrite", False):
        raise Fail(
            "CONFLICT",
            f"A file already exists at {path}; pass overwrite: true to replace it",
            taken or {"fileTaken": True},
        )
    return dest


def write_file(dest: Path, data: bytes) -> None:
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)


# -- Runs --------------------------------------------------------------------


def set_status(run: dict[str, Any], status: str, **fields: Any) -> None:
    with LIB.lock:
        run["status"] = status
        run.update(fields)
    if "no-events" not in FLAGS:
        OUT.event("run://updated", {"runId": run["id"]})


def run_groups(run: dict[str, Any]) -> list[dict[str, Any]]:
    """The enabled groups of a run's beam."""
    beam = (run["params"] or {}).get("beam") or {}
    return [g for g in beam.get("groups", []) if g.get("enabled", True)]


def group_particles(group: dict[str, Any]) -> int:
    source = group["source"]
    if source["kind"] == "particle_list":
        return int(source["asset"]["n_particles"])
    return int(source["n_particles"])


def run_seconds(run: dict[str, Any]) -> float:
    if "run-seconds" in FLAGS:
        return float(FLAGS["run-seconds"])
    return 0.2 + sum(map(group_particles, run_groups(run))) / 10_000


def _statistics(launched: int, transmitted: int, fwhm: float) -> dict[str, Any]:
    std = fwhm / FWHM_PER_SIGMA
    some = transmitted > 0
    return {
        "n_launched": launched,
        "n_transmitted": transmitted,
        "transmission": transmitted / launched if launched else 0.0,
        "launched_current_a": None,
        "transmitted_current_a": None,
        "net_transmitted_current_a": None,
        "exit_energy_mean_ev": 1000.0 if some else None,
        "exit_energy_std_ev": 0.0 if some else None,
        "exit_energy_fwhm_ev": 0.0 if some else None,
        "spot_mean_m": 0.0 if some else None,
        "spot_std_m": std if some else None,
        "spot_fwhm_m": fwhm if some else None,
        "spot_std_xyz_m": [std, std, 0.0] if some else None,
        "spot_radius_rms_m": std if some else None,
        "spot_radius_std_m": std / 2 if some else None,
        "elapsed_mean_s": 7.0e-7 if some else None,
        "elapsed_std_s": 1.0e-9 if some else None,
        "arrival_mean_s": 7.0e-7 if some else None,
        "arrival_std_s": 1.0e-9 if some else None,
        "termination_by_reason": {
            word: count
            for word, count in (
                ("passed_detector", transmitted),
                ("hit_electrode", launched - transmitted),
            )
            if count
        },
    }


def invented_summary(run: dict[str, Any]) -> dict[str, Any]:
    """Made-up numbers: the spot is smallest at a focus voltage of -14 kV.

    Each group transmits 82 % of its particles, rounded down.
    """
    electrodes = LIB.geometries[run["geometryId"]]["data"]["groups"]
    focus = next(
        (g["voltage"] for g in electrodes if "focus" in g["name"].lower()), None
    )
    offset = 0.0 if focus is None else (focus + 14_000.0) / 1_000.0
    fwhm = 2.0e-5 + 1.5e-6 * offset * offset
    groups = [
        {"name": g["name"]}
        | _statistics(group_particles(g), group_particles(g) * 82 // 100, fwhm)
        for g in run_groups(run)
    ]
    launched = sum(g["n_launched"] for g in groups)
    transmitted = sum(g["n_transmitted"] for g in groups)
    return _statistics(launched, transmitted, fwhm) | {
        "domain": "axisym",
        "transmission_curve": None,
        "spot_axes": None,
        "groups": groups,
    }


def _histogram(count: int, low: float, high: float, bins: int) -> Any:
    if count == 0:
        return None
    if low == high:
        return {"count": count, "min": low, "max": high, "mean": low, "bins": [count]}
    filled = [count // bins] * bins
    filled[-1] += count - sum(filled)
    return {
        "count": count,
        "min": low,
        "max": high,
        "mean": (low + high) / 2,
        "bins": filled,
    }


def _histograms(stats: dict[str, Any]) -> dict[str, Any]:
    launched, transmitted = stats["n_launched"], stats["n_transmitted"]
    return {
        "input_energies_ev": _histogram(launched, 1000.0, 1000.0, 30),
        "exit_energies_ev": _histogram(transmitted, 1000.0, 1000.0, 30),
        "exit_positions_m": _histogram(transmitted, -1.0e-4, 1.0e-4, 25),
        "exit_elapsed_s": _histogram(transmitted, 6.9e-7, 7.1e-7, 30),
        "exit_radii_m": _histogram(transmitted, 0.0, 1.0e-4, 25),
        "exit_times_s": None,
    }


def invented_distributions(summary: dict[str, Any]) -> dict[str, Any]:
    return _histograms(summary) | {
        "groups": [{"name": g["name"]} | _histograms(g) for g in summary["groups"]]
    }


def state_table(run: dict[str, Any], only_transmitted: bool = False) -> bytes:
    """An invented final state table: one row for each launched particle."""
    lines = [
        "# ionforge-particles 1",
        "# record: state",
        "# units: -, -, -, -, m, m, m, m/s, m/s, m/s, s, s, s, amu, e, A",
        "# columns: particle_id,group,termination,transmitted,x,y,z,vx,vy,vz,"
        "t,t_birth,elapsed,mass_amu,charge_number,current_a",
    ]
    particle = 0
    for index, stats in enumerate(run["_summary"]["groups"]):
        for k in range(stats["n_launched"]):
            passed = k < stats["n_transmitted"]
            word = "passed_detector" if passed else "hit_electrode"
            if passed or not only_transmitted:
                lines.append(
                    f"{particle},{index},{word},{int(passed)},"
                    "0e0,0e0,5e-2,0e0,0e0,6.9e4,7e-7,0e0,7e-7,3.9948e1,1,"
                )
            particle += 1
    return ("\n".join(lines) + "\n").encode("utf-8")


def continuation_list(run: dict[str, Any]) -> bytes:
    """The transmitted particles of a run as a particle list file."""
    count = run["_summary"]["n_transmitted"]
    return list_file(
        [f"{k}e-6,0,5e-2,0,0,6.9e4,7e-7,3.9948e1,1," for k in range(count)]
    )


def run_worker(run: dict[str, Any]) -> None:
    started_ms = int(time.time() * 1000)
    set_status(run, "running", startedAt=now())
    OUT.event("solver://started", {"runId": run["id"], "startedAtMs": started_ms})
    deadline = time.monotonic() + run_seconds(run)
    while time.monotonic() < deadline and not run["_cancel"].is_set():
        run["_cancel"].wait(0.02)
    if run["_cancel"].is_set():
        outcome, status, error = "cancelled", "cancelled", None
    elif "run-fails" in FLAGS:
        outcome, status, error = "failed", "failed", "the beam left the domain"
    elif "run-not-within-tolerance" in FLAGS:
        outcome, status, error = "not_within_tolerance", "not_within_tolerance", None
    else:
        outcome, status, error = "succeeded", "completed", None
    OUT.event(
        "solver://exited",
        {
            "runId": run["id"],
            "outcome": outcome,
            "exitCode": 0 if outcome == "succeeded" else 1,
            "signal": None,
            "error": error,
            "startedAtMs": started_ms,
            "finishedAtMs": int(time.time() * 1000),
        },
    )
    set_status(run, status, completedAt=now(), errorMessage=error)


def result_item(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "res-" + run["id"],
        "runId": run["id"],
        "summary": run["_summary"],
        "distributions": invented_distributions(run["_summary"]),
        "solverMeta": {"note": "invented"},
        "terminationStats": {
            "by_reason": run["_summary"]["termination_by_reason"],
        },
        "warnings": [],
        "transmission": {
            "detector_plane_z": None,
            "detector_plane": {"centre": [0.0, 0.0, 0.05], "normal": [0.0, 0.0, 1.0]},
            "slit": None,
            "slit_at_last_point": False,
        },
        "fileSize": 2048,
        "spaceCharge": space_charge_mark(run),
        "createdAt": run["completedAt"],
    }


def space_charge_mark(run: dict[str, Any]) -> dict[str, Any] | None:
    if run["status"] == "not_within_tolerance":
        return {"status": "not_within_tolerance", "reason": "iteration limit"}
    return None


def export_notes(run: dict[str, Any]) -> list[str]:
    if run["status"] == "not_within_tolerance":
        return [
            f"Run {run['seq']} is not within tolerance: its space-charge iteration"
            " did not reach the requested tolerance."
        ]
    return []


def result_document(run: dict[str, Any]) -> bytes:
    body = {"summary": result_item(run)["summary"], "runId": run["id"]}
    return json.dumps(body, indent=1).encode("utf-8")


def _npy(shape: tuple[int, ...]) -> bytes:
    header = repr({"descr": "<f8", "fortran_order": False, "shape": shape})
    header += " " * (63 - (len(header) + 10) % 64) + "\n"
    count = 1
    for size in shape:
        count *= size
    return (
        b"\x93NUMPY\x01\x00"
        + len(header).to_bytes(2, "little")
        + header.encode("latin1")
        + bytes(8 * count)
    )


def field_archive() -> bytes:
    """An invented field file: zeros in NumPy's .npz layout."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("potential.npy", _npy((4, 6)))
        archive.writestr("r.npy", _npy((4,)))
        archive.writestr("z.npy", _npy((6,)))
    return buffer.getvalue()


def check_params(params: Any) -> None:
    """Refuse what the engine refuses in the beam of a model or a run."""
    if not isinstance(params, dict) or "beam" not in params:
        return
    beam = params["beam"]
    if not isinstance(beam, dict) or not isinstance(beam.get("groups"), list):
        raise Fail("BAD_REQUEST", "beam: a beam is a full list of groups")
    stored = {entry["sha256"]: entry for entry in LIB.lists.values()}
    for group in beam["groups"]:
        source = group.get("source") if isinstance(group, dict) else None
        if not isinstance(source, dict) or not {"id", "name"} <= set(group):
            raise Fail("BAD_REQUEST", "beam.groups: a group needs id, name and source")
        if source.get("kind") == "particle_list":
            asset = source.get("asset") or {}
            entry = stored.get(asset.get("sha256"))
            if entry is None or entry["nParticles"] != asset.get("n_particles"):
                raise Fail(
                    "BAD_REQUEST",
                    f"Group {group['name']!r}: the particle list is not in the library",
                )


def editable_model(model_id: Any) -> dict[str, Any]:
    m = LIB.get(LIB.models, "model", model_id)
    if m["isTemplate"]:
        raise Fail("BAD_REQUEST", f"{m['name']} is a built-in template: clone it")
    return m


def run_with_result(inp: dict[str, Any]) -> dict[str, Any]:
    run = LIB.get(LIB.runs, "run", inp.get("id") or inp.get("runId"))
    if run["status"] not in ("completed", "not_within_tolerance"):
        raise Fail("CONFLICT", f"run {run['id']} is {run['status']}")
    if run["filesDeletedAt"] is not None:
        raise Fail("NOT_FOUND", "the run's files were deleted")
    return run


# -- Procedures ----------------------------------------------------------------


def handle(path: str, inp: Any) -> Any:  # noqa: C901 - one dispatch table
    if not isinstance(inp, dict):
        raise Fail("BAD_REQUEST", "input must be an object")
    procedure = SPEC["procedures"].get(path)
    if procedure is not None:
        unknown = undeclared_keys(inp, procedure["input"])
        if unknown:
            raise Fail("BAD_REQUEST", f"unknown keys: {', '.join(sorted(unknown))}")
    with LIB.lock:
        LIB.calls[path] = LIB.calls.get(path, 0) + 1
    stamp = now()

    if path == "engine.hello":
        if "hello-file" in FLAGS:
            return json.loads(Path(FLAGS["hello-file"]).read_text(encoding="utf-8"))
        hello = {
            "protocol": int(FLAGS.get("protocol", SPEC["protocol"])),
            "protocolSha256": FLAGS.get(
                "hash", hashlib.sha256(PROTOCOL_BYTES).hexdigest()
            ),
            "appVersion": "0.0.0-fake",
            "solver": "fake-solver-build",
        }
        if "no-hash" in FLAGS:
            del hello["protocolSha256"]
        return hello
    if path == "fake.echo":
        return inp
    if path == "fake.sleep":
        time.sleep(float(inp.get("seconds", 0)))
        return inp.get("value")
    if path == "fake.big":
        return "x" * int(inp["chars"])
    if path == "fake.error":
        raise Fail(inp["code"], inp.get("message", "failed"), inp.get("data"))
    if path == "fake.crash":
        OUT.err("[engine] the fake engine crashed on purpose")
        os._exit(EXIT["unclean"])
    if path == "fake.noise":
        OUT.raw(b"this line is not JSON\n")
        OUT.line(
            {
                "id": None,
                "ok": False,
                "error": {"code": "BAD_REQUEST", "status": 400, "message": "parse"},
            }
        )
        return "after noise"
    if path == "fake.spawn":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        return child.pid
    if path == "fake.stats":
        with LIB.lock:
            return dict(LIB.calls)

    with LIB.lock:
        if path == "projects.create":
            p = {
                "id": "prj-" + uuid.uuid4().hex[:12],
                "name": need_str(inp, "name"),
                "description": inp.get("description"),
                "createdAt": stamp,
                "updatedAt": stamp,
            }
            LIB.projects[p["id"]] = p
            return LIB.project_out(p)
        if path == "projects.list":
            items = [LIB.project_out(p) for p in reversed(LIB.projects.values())]
            return page(items, inp)
        if path == "projects.get":
            return LIB.project_out(
                LIB.get(LIB.projects, "project", inp.get("id")), True
            )
        if path == "projects.update":
            p = LIB.get(LIB.projects, "project", inp.get("id"))
            for key in ("name", "description"):
                if key in inp:
                    p[key] = inp[key]
            p["updatedAt"] = stamp
            return LIB.project_out(p)
        if path == "projects.delete":
            LIB.get(LIB.projects, "project", inp.get("id"))
            del LIB.projects[inp["id"]]
            return {"deleted": True}

        if path == "geometries.create":
            LIB.get(LIB.projects, "project", inp.get("projectId"))
            data = inp.get("geometryData")
            if not isinstance(data, dict):
                raise Fail("BAD_REQUEST", "geometryData is required")
            g = LIB.new_geometry(need_str(inp, "name"), inp["projectId"], data, stamp)
            LIB.geometries[g["id"]] = g
            return LIB.geometry_out(g)
        if path == "geometries.get":
            g = LIB.get(LIB.geometries, "geometry", inp.get("id"))
            return LIB.geometry_out(g, data=inp.get("includeData", True))
        if path == "geometries.list":
            items = [LIB.geometry_out(g) for g in LIB.geometries.values()]
            return page(items, inp)
        if path == "geometries.update":
            g = LIB.get(LIB.geometries, "geometry", inp.get("id"))
            at_revision(inp, revision_of(g["data"]), GEOMETRY_CHANGED)
            if "geometryData" in inp:
                g["data"] = inp["geometryData"]
            for key in ("name", "description"):
                if key in inp:
                    g[key] = inp[key]
            g["updatedAt"] = stamp
            return LIB.geometry_out(g)
        if path == "geometries.delete":
            LIB.get(LIB.geometries, "geometry", inp.get("id"))
            del LIB.geometries[inp["id"]]
            return {"deleted": True}

        if path == "models.listTemplates":
            items = [LIB.model_out(m) for m in LIB.models.values() if m["isTemplate"]]
            return page(items, inp, 50)
        if path == "models.list":
            items = [
                LIB.model_out(m)
                for m in LIB.models.values()
                if inp.get("projectId") in (None, m["projectId"])
            ]
            return page(items, inp)
        if path in ("models.clone", "models.create"):
            project_id = inp.get("projectId")
            LIB.get(LIB.projects, "project", project_id)
            if path == "models.clone":
                source = LIB.get(LIB.models, "model", inp.get("templateId"))
                geometry = LIB.get(LIB.geometries, "geometry", source["geometryId"])
                copy = LIB.new_geometry(
                    geometry["name"],
                    project_id,
                    json.loads(json.dumps(geometry["data"])),
                    stamp,
                )
                LIB.geometries[copy["id"]] = copy
                geometry_id, params = copy["id"], source["params"]
            else:
                geometry_id, params = inp.get("geometryId"), inp.get("params", {})
                check_params(params)
            m = {
                "id": "mdl-" + uuid.uuid4().hex[:12],
                "projectId": project_id,
                "name": need_str(inp, "name"),
                "description": inp.get("description"),
                "simulatorType": "ion_optics",
                "geometryId": geometry_id,
                "params": params,
                "isTemplate": False,
                "createdAt": stamp,
                "updatedAt": stamp,
            }
            LIB.models[m["id"]] = m
            return LIB.model_out(m)
        if path == "models.get":
            return LIB.model_out(LIB.get(LIB.models, "model", inp.get("id")), True)
        if path == "models.update":
            m = editable_model(inp.get("id"))
            at_revision(inp, model_revision(m), MODEL_CHANGED)
            check_params(inp.get("params"))
            for key in ("name", "description", "geometryId", "params"):
                if key in inp:
                    m[key] = inp[key]
            m["updatedAt"] = stamp
            return LIB.model_out(m)
        if path == "models.delete":
            editable_model(inp.get("id"))
            del LIB.models[inp["id"]]
            return {"deleted": True}
        if path == "models.runs.create":
            m = editable_model(inp.get("modelId"))
            check_params(inp.get("params"))
            LIB.seq += 1
            run = {
                "id": "run-" + uuid.uuid4().hex[:12],
                "modelId": m["id"],
                "seq": LIB.seq,
                "status": "queued",
                "simulatorType": "ion_optics",
                "geometryId": m["geometryId"],
                "params": (m["params"] or {}) | inp.get("params", {}),
                "kind": "full",
                "errorMessage": None,
                "errorCode": None,
                "createdAt": stamp,
                "startedAt": None,
                "completedAt": None,
                "filesDeletedAt": None,
                "mechanics": "classical",
                "solverCommit": None,
                "appVersion": "0.0.0-fake",
                "parentRunId": inp.get("parentRunId"),
                "note": None,
                "_cancel": threading.Event(),
            }
            run["_summary"] = invented_summary(run)
            LIB.runs[run["id"]] = run
            worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
            run["_worker"] = worker
            worker.start()
            return LIB.run_out(run)
        if path == "models.runs.list":
            runs = [r for r in LIB.runs.values() if r["modelId"] == inp.get("modelId")]
            return page([LIB.run_out(r, "item") for r in reversed(runs)], inp)

        if path == "runs.get":
            return LIB.run_out(LIB.get(LIB.runs, "run", inp.get("id")), "detail")
        if path == "runs.list":
            runs = list(reversed(LIB.runs.values()))
            if "status" in inp:
                runs = [r for r in runs if r["status"] == inp["status"]]
            return page([LIB.run_out(r, "entry") for r in runs], inp)
        if path == "runs.cancel":
            run = LIB.get(LIB.runs, "run", inp.get("id"))
            if run["status"] in ("queued", "running"):
                run["_cancel"].set()
    if path == "runs.cancel":
        run["_worker"].join(5)
        return LIB.run_out(run)
    with LIB.lock:
        if path == "runs.setNote":
            run = LIB.get(LIB.runs, "run", inp.get("id"))
            run["note"] = inp.get("note")
            return LIB.run_out(run)
        if path == "runs.delete":
            run = LIB.get(LIB.runs, "run", inp.get("id"))
            if run["status"] in ("queued", "running"):
                raise Fail("BAD_REQUEST", "the run has not ended")
            del LIB.runs[run["id"]]
            return {"deleted": True}
        if path == "runs.deleteFiles":
            run = run_with_result(inp)
            run["filesDeletedAt"] = stamp
            return LIB.run_out(run)
        if path == "results.list":
            run = run_with_result(inp)
            return page([result_item(run)], inp)
        if path == "runs.resultFiles":
            run = run_with_result(inp)
            doc = result_document(run)
            return {
                "items": [
                    {
                        "name": "result",
                        "mediaType": "application/json",
                        "sizeBytes": len(doc),
                        "sha256": hashlib.sha256(doc).hexdigest(),
                    },
                    {
                        "name": "field",
                        "mediaType": "application/x-npz",
                        "sizeBytes": None,
                        "sha256": None,
                    },
                    {
                        "name": "state",
                        "mediaType": "text/csv",
                        "sizeBytes": len(state_table(run)),
                        "sha256": hashlib.sha256(state_table(run)).hexdigest(),
                    },
                ]
            }
        if path == "runs.exportResultFile":
            run = run_with_result(inp)
            name = inp.get("name")
            files = {
                "result": (result_document, "application/json"),
                "field": (lambda _run: field_archive(), "application/x-npz"),
                "state": (state_table, "text/csv"),
            }
            if name not in files:
                raise Fail("BAD_REQUEST", "name must be result, field or state")
            dest = dest_path(inp)
            make, media_type = files[name]
            data = make(run)
            write_file(dest, data)
            return {
                "name": name,
                "path": str(dest),
                "mediaType": media_type,
                "sizeBytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "notes": export_notes(run),
            }
        if path == "runs.exportParticles":
            run = run_with_result(inp)
            kind = inp.get("kind")
            if kind not in ("final", "transmitted", "continuation"):
                raise Fail("BAD_REQUEST", "Input validation failed")
            transmitted = run["_summary"]["n_transmitted"]
            if kind != "final" and transmitted == 0:
                raise Fail(
                    "BAD_REQUEST", "The run has no transmitted particle to export"
                )
            dest = dest_path(inp, {"particleList": {"code": "target_exists"}})
            if kind == "continuation":
                data = continuation_list(run)
            else:
                data = state_table(run, only_transmitted=kind == "transmitted")
            write_file(dest, data)
            return {
                "kind": kind,
                "path": str(dest),
                "nParticles": run["_summary"]["n_launched"]
                if kind == "final"
                else transmitted,
                "sizeBytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "notes": export_notes(run),
            }
        if path == "particleLists.importFile":
            source = need_str(inp, "path")
            rows = read_list(source, inp.get("species"))
            data = list_file(rows)
            digest = hashlib.sha256(data).hexdigest()
            for entry in LIB.lists.values():
                if entry["sha256"] == digest:
                    return {"list": entry, "created": False}
            name = inp.get("name", Path(source).name.split(".")[0])
            check_list_name(name)
            entry = {
                "id": "lst-" + digest[:12],
                "name": name,
                "sha256": digest,
                "nParticles": len(rows),
                "byteSize": len(data),
                "createdAt": now(),
                "origin": Path(source).name,
            }
            LIB.lists[entry["id"]] = entry
            LIB.list_files[entry["id"]] = data
            return {"list": entry, "created": True}
        if path == "particleLists.exportFile":
            entry = LIB.get(LIB.lists, "particle list", inp.get("id"))
            dest = dest_path(inp, {"particleList": {"code": "target_exists"}})
            data = LIB.list_files[entry["id"]]
            write_file(dest, data)
            return {
                "path": str(dest),
                "sizeBytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        if path == "particleLists.list":
            return {"items": list(LIB.lists.values())}
        if path == "particleLists.get":
            return LIB.get(LIB.lists, "particle list", inp.get("id"))
        if path == "models.exportFile":
            m = LIB.get(LIB.models, "model", inp.get("modelId"))
            dest = dest_path(inp)
            body = {
                "fakeBundle": 1,
                "model": m,
                "data": LIB.geometries[m["geometryId"]],
            }
            data = json.dumps(body).encode("utf-8")
            write_file(dest, base64.b64encode(data))
            return {"path": str(dest), "sizeBytes": len(base64.b64encode(data))}
        if path == "models.importFile":
            project_id = inp.get("projectId")
            LIB.get(LIB.projects, "project", project_id)
            source = Path(need_str(inp, "path"))
            try:
                body = json.loads(base64.b64decode(source.read_bytes()))
            except (OSError, ValueError) as exc:
                raise Fail("BAD_REQUEST", f"not a model file: {exc}") from None
            g = LIB.new_geometry(
                body["data"]["name"], project_id, body["data"]["data"], stamp
            )
            LIB.geometries[g["id"]] = g
            m = dict(body["model"], id="mdl-" + uuid.uuid4().hex[:12])
            m.update(projectId=project_id, geometryId=g["id"], isTemplate=False)
            LIB.models[m["id"]] = m
            return {"imported": {"modelId": m["id"], "name": m["name"], "runs": 0}}
    raise Fail("NOT_FOUND", f"no procedure {path!r}")


def serve_line(raw: bytes) -> None:
    if raw.endswith(b"\r\n"):
        OUT.line(_error(None, "BAD_REQUEST", "request line ends with CRLF"))
        return
    try:
        request = json.loads(raw.rstrip(b"\n").decode("utf-8"))
        if not isinstance(request, dict) or not isinstance(request.get("path"), str):
            raise ValueError("not a request")
    except ValueError as exc:
        OUT.line(_error(None, "BAD_REQUEST", f"cannot parse the request: {exc}"))
        return
    request_id = request.get("id")
    with OUT.lock:
        OUT.record("in", request)
    if "flood" in FLAGS:
        for i in range(2000):
            OUT.err(f"[engine] noise line {i} " + "z" * 80)
        for _ in range(200):
            OUT.event("run://updated", {"runId": "run-unrelated"})
    try:
        value = handle(request["path"], request.get("input", {}))
    except Fail as exc:
        OUT.line(_error(request_id, exc.code, exc.message, exc.data))
        return
    except Exception as exc:  # noqa: BLE001 - every failure must answer
        OUT.line(_error(request_id, "INTERNAL_SERVER_ERROR", repr(exc)))
        return
    if FLAGS.get("bad-reply") == request["path"]:
        value = {"unexpected": True}
    OUT.line({"id": request_id, "ok": True, "value": value})


def _error(request_id: Any, code: str, message: str, data: Any = None) -> Any:
    error: dict[str, Any] = {"code": code, "status": STATUS[code], "message": message}
    if data is not None:
        error["data"] = data
    return {"id": request_id, "ok": False, "error": error}


def take_lock(lock: Any) -> bool:
    """Lock the library for this process; the OS frees it when the process ends."""
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def main(argv: list[str]) -> int:
    if argv[1:2] != ["--engine"] or argv[2:3] != ["--library"] or len(argv) != 4:
        OUT.err("[engine] usage: fake_engine.py --engine --library <folder>")
        return EXIT["refused"]
    library = argv[3]
    if "busy" in FLAGS:
        OUT.err(
            f"[engine] This library is open in another IonForge process ({library})."
        )
        return EXIT["refused"]
    if "refuse" in FLAGS or not os.path.isdir(library):
        OUT.err(f"[engine] cannot open the library folder ({library}).")
        return EXIT["refused"]
    global LIBRARY
    LIBRARY = library
    lock = open(os.path.join(library, ".fake-engine.lock"), "a+b")  # noqa: SIM115 - held until exit
    if not take_lock(lock):
        OUT.err(
            f"[engine] This library is open in another IonForge process ({library})."
        )
        return EXIT["refused"]
    if "ignore-term" in FLAGS and os.name != "nt":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

    workers: list[threading.Thread] = []
    for raw in iter(sys.stdin.buffer.readline, b""):
        worker = threading.Thread(target=serve_line, args=(raw,))
        worker.start()
        workers.append(worker)
    for worker in workers:
        worker.join()
    if "ignore-eof" in FLAGS:
        while True:
            time.sleep(1)
    with LIB.lock:
        active = [r for r in LIB.runs.values() if r["status"] in ("queued", "running")]
    for run in active:
        run["_cancel"].set()
    for run in active:
        run["_worker"].join(5)
    if "unclean" in FLAGS:
        OUT.err("[engine] a run did not stop in time")
        return EXIT["unclean"]
    return EXIT["clean"]


if __name__ == "__main__":
    sys.exit(main(sys.argv))
