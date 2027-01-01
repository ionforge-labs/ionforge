"""A stand-in for the desktop app's engine mode, for the SDK's tests.

Run as ``python fake_engine.py --engine --library <folder>``. It speaks the
newline-delimited JSON protocol of the vendored protocol file with invented,
schema-valid data, and keeps its library in memory. It checks each input
against the protocol file as the engine does. Standard library only.

Behaviour is set by the ``FAKE_ENGINE`` environment variable, a comma list of
``flag`` or ``flag=value`` items:

- ``protocol=N``: report protocol N in ``engine.hello``.
- ``no-hash``: leave ``protocol_sha256`` out of ``engine.hello``.
- ``hash=HEX``: report HEX as ``protocol_sha256``.
- ``hello-file=PATH``: answer ``engine.hello`` with the JSON value in PATH.
- ``busy``: refuse to start because the library is open elsewhere (exit 2).
- ``refuse``: refuse to start for another reason (exit 2).
- ``unclean``: exit 3 after stdin closes.
- ``ignore-eof``: keep running after stdin closes.
- ``ignore-term``: ignore SIGTERM (POSIX).
- ``lists``: start with two particle lists in the library.
- ``no-events``: send no ``run.updated`` events.
- ``run-seconds=S``: how long a run stays ``running`` (default 0.2 s plus
  0.1 ms per particle).
- ``run-fails``: runs end ``failed``.
- ``verdict=STATE``: the verdict state of every result (default ``usable``).
  ``not_usable`` and any state the protocol does not know get the reasons of
  a space-charge field that is not within tolerance.
- ``run-not-within-tolerance``: the same as ``verdict=not_usable``.
- ``result-missing``: a completed run has no result (``result_state``
  ``missing``).
- ``absent-results``: ``runs.get_result`` answers no item where the engine
  refuses: for a ``field_only`` run, and after ``runs.delete_files``, which
  then deletes the result too.
- ``flood``: write 2,000 stderr lines and 200 events before each reply.
- ``bom``: start the first stdout line with a UTF-8 byte order mark.
- ``bad-reply=PATH``: answer procedure PATH with a value that breaks its
  output schema.
- ``transcript=PATH``: append each request (``{"in": ...}``) and each stdout
  line (``{"out": ...}``) to PATH as JSON lines.

The library has one template, ``template-einzel`` (``Einzel Lens``), with the
electrodes ``Entry Electrode``, ``Focus Electrode`` and ``Exit Electrode``.
Its results are invented: each beam group transmits 82 % of its particles,
and the spot is smallest at a focus voltage of -14 kV.

Extra procedures for tests: ``fake.echo`` (returns its input),
``fake.sleep`` (``{"seconds", "value"}``), ``fake.big`` (``{"chars"}``),
``fake.error`` (an error with the keys of its input: ``code``, and
optionally ``reason``, ``message``, ``hint``, ``path``, ``data``, ``also``),
``fake.crash`` (exits 3 without a reply), ``fake.noise`` (writes a line that
is not JSON and a reply with a null id, then answers), ``fake.stats`` (calls
per path), ``fake.spawn`` (starts a long-lived child process and returns its
pid).
"""

from __future__ import annotations

import base64
import copy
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
from schema_check import errors, undeclared_keys  # noqa: E402

PROTOCOL_FILE = (
    Path(__file__).resolve().parents[2]
    / "src/ionforge/desktop/_protocol/engine-protocol.json"
)
PROTOCOL_BYTES = PROTOCOL_FILE.read_bytes()
SPEC = json.loads(PROTOCOL_BYTES)
EXIT = SPEC["exitCodes"]
TEMPLATE_ID = "template-einzel"
APP_VERSION = "0.0.0-fake"
SOLVER = "fake-solver-build"
FWHM_PER_SIGMA = 2.3548200450309493
ACTIVE = ("queued", "running")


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
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Fail(Exception):
    """An error reply: the seven keys of the protocol's error object."""

    def __init__(
        self,
        code: str,
        reason: str,
        message: str,
        *,
        hint: str | None = None,
        path: str | None = None,
        data: dict[str, Any] | None = None,
        also: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.body = {
            "code": code,
            "reason": reason,
            "message": message,
            "hint": hint,
            "path": path,
            "data": data or {},
            "also": also or [],
        }


def not_found(kind: str, item_id: Any) -> Fail:
    return Fail(
        "not_found",
        f"library.not_found.{kind}",
        f"{kind.replace('_', ' ').capitalize()} not found",
        data={"kind": kind, "id": item_id},
    )


def stale() -> Fail:
    return Fail(
        "conflict",
        "model.revision_conflict",
        "The model was changed by another writer since it was read. "
        "The save wrote nothing.",
        hint="Read it again, then make the change.",
        path="expected_revision",
    )


def bad_path(message: str) -> Fail:
    return Fail("invalid", "input.invalid.path", message)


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


# -- The template --------------------------------------------------------------


def ring(index: int, key: str, name: str, z0: float, volts: float) -> dict[str, Any]:
    """One electrode of the template: a 5 mm ring from r = 5 mm to r = 15 mm."""
    corners = [(0.005, z0), (0.015, z0), (0.015, z0 + 0.005), (0.005, z0 + 0.005)]
    prefix = f"e{index}"
    vertices = [
        {"id": f"{prefix}-v{k}", "position_m": [r, 0.0, z]}
        for k, (r, z) in enumerate(corners)
    ]
    edges = [
        {
            "id": f"{prefix}-e{k}{(k + 1) % 4}",
            "start_vertex_id": f"{prefix}-v{k}",
            "end_vertex_id": f"{prefix}-v{(k + 1) % 4}",
            "face_ids": [f"{prefix}-f"],
        }
        for k in range(4)
    ]
    face = {
        "id": f"{prefix}-f",
        "vertex_ids": [v["id"] for v in vertices],
        "edge_ids": [e["id"] for e in edges],
    }
    electrode = {
        "id": f"g-{key}",
        "name": name,
        "color": "#888888",
        "voltage_v": volts,
        "face_ids": [face["id"]],
        "edge_ids": [],
    }
    return {"vertices": vertices, "edges": edges, "face": face, "electrode": electrode}


def template_geometry() -> dict[str, Any]:
    parts = [
        ring(1, "entry", "Entry Electrode", -0.011, 0.0),
        ring(2, "focus", "Focus Electrode", -0.003, -2000.0),
        ring(3, "exit", "Exit Electrode", 0.005, 0.0),
    ]
    return {
        "format_version": 2,
        "symmetry": "axisymmetric",
        "vertices": [v for p in parts for v in p["vertices"]],
        "edges": [e for p in parts for e in p["edges"]],
        "faces": [p["face"] for p in parts],
        "domain": {"size_m": [0.03, 0.03, 0.04]},
        "electrodes": [p["electrode"] for p in parts],
        "electrode_order": [p["electrode"]["id"] for p in parts],
    }


def template_params() -> dict[str, Any]:
    """The template's beam: one group of argon ions from a point by the axis."""
    group = {
        "id": "beam",
        "name": "beam",
        "enabled": True,
        "source": {
            "kind": "distribution",
            "species": {"mass_u": 40, "charge_number": 1},
            "n_particles": 50,
            "seed": 42,
            "frame": {"origin_m": [0.0005, -0.015], "axis": [0, 1]},
            "revolve": False,
            "transverse": {
                "kind": "separable",
                "position": {"kind": "point"},
                "direction": {"kind": "gaussian", "slope_std": 0.0148},
            },
            "energy": {"kind": "fixed", "value_ev": 1000},
            "time": {"kind": "fixed", "value_s": 0},
        },
    }
    return {
        "beam": {"groups": [group]},
        "solver": {"kind": "bem", "outer_boundary": {"kind": "open"}},
        "integrator": {
            "initial_step_s": 1e-12,
            "max_time_s": 5e-07,
            "max_steps": 50000,
            "store_trajectories": True,
        },
        "reference_ray": {"kind": "follow_group", "beam_group_id": "beam"},
        "detector": {"kind": "plane"},
    }


# -- Particle list files ---------------------------------------------------------

LIST_HEAD = (
    "# ionforge-particles 1\n"
    "# record: source\n"
    "# units: m, m/s, s, amu, e, A\n"
    "# columns: x,y,z,vx,vy,vz,t,mass_amu,charge_number,current_a\n"
)


def list_file(rows: list[str]) -> bytes:
    """A particle list file with the given rows."""
    return (LIST_HEAD + "".join(row + "\n" for row in rows)).encode("utf-8")


def list_refusal(kind: str, message: str, **data: Any) -> Fail:
    return Fail("invalid", f"particle_list.invalid.{kind}", message, data=data)


def read_list(path: str, species: Any) -> list[str]:
    """The rows of a particle list file, each with its species columns.

    Refuses a small part of what the engine refuses, in the engine's shape.
    """
    source_path(path)
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        raise Fail(
            "invalid", "file.invalid.unreadable", f"cannot read {path}"
        ) from None
    if not lines or lines[0] != "# ionforge-particles 1":
        raise list_refusal(
            "bad_format", "line 1, header: not a particle list", line=1, part="header"
        )
    if "# record: state" in lines[:4]:
        raise list_refusal(
            "state_record",
            "line 2, record: this is a run state table. To continue, export a "
            "continuation list from the run",
            line=2,
            part="record",
        )
    columns = next(
        (x.split(":", 1)[1].strip().split(",") for x in lines if "# columns:" in x), []
    )
    in_file = "mass_amu" in columns
    if in_file and species is not None:
        raise list_refusal(
            "species_in_file", "species: the file states its own species"
        )
    if not in_file and species is None:
        raise list_refusal(
            "species_missing", "species: the file has no species columns"
        )
    if species is not None and species["charge_number"] == 0:
        raise list_refusal(
            "species_argument",
            "species.charge_number: expected a signed 32-bit integer that is not 0",
            part="species.charge_number",
        )
    rows = [x for x in lines if x and not x.startswith("#")]
    if not in_file:
        tail = f",{species['mass_amu']},{species['charge_number']},"
        rows = [row + tail for row in rows]
    if not rows:
        raise list_refusal("empty", "rows: the list has no particle")
    for number, row in enumerate(rows, 5):
        if row.count(",") != 9:
            raise list_refusal(
                "bad_value",
                f"line {number}, fields: expected 10 values",
                line=number,
                part="fields",
            )
    return rows


def check_list_name(name: str) -> None:
    if not name or name != name.strip() or any(ord(c) < 32 or c in "/\\" for c in name):
        raise Fail(
            "invalid",
            "input.invalid",
            "name: expected one line of text with no space at either end, "
            'no control character, "/" or "\\"',
        )


def list_entry(name: str, data: bytes, rows: int, origin: str) -> dict[str, Any]:
    digest = hashlib.sha256(data).hexdigest()
    return {
        "id": "lst-" + digest[:12],
        "name": name,
        "sha256": digest,
        "n_particles": rows,
        "size_bytes": len(data),
        "created_at": now(),
        "origin": origin,
    }


# -- Paths -----------------------------------------------------------------------


def inside_library(path: str) -> bool:
    return bool(LIBRARY) and Path(os.path.realpath(path)).is_relative_to(
        os.path.realpath(LIBRARY or "")
    )


def source_path(path: str) -> Path:
    if not os.path.isabs(path):
        raise bad_path(f"The path must be absolute: {path}")
    if inside_library(path):
        raise bad_path(f"{path} is inside the library folder")
    if not os.path.isfile(path):
        raise Fail("invalid", "path.not_readable", f"No file at {path}")
    return Path(path)


def dest_path(inp: dict[str, Any], suffix: str | None = None) -> Path:
    path = inp["path"]
    if not os.path.isabs(path):
        raise bad_path(f"The path must be absolute: {path}")
    if inside_library(path):
        raise bad_path(f"{path} is inside the library folder")
    dest = Path(path)
    if not dest.parent.is_dir():
        raise bad_path(f"The folder of {path} does not exist")
    if dest.is_dir():
        raise bad_path(f"{path} is a folder")
    if suffix and not path.endswith(suffix):
        raise bad_path(f"The path must end in {suffix}: {path}")
    if dest.exists() and not inp.get("overwrite", False):
        raise Fail(
            "conflict",
            "path.exists",
            f"A file already exists at {path}; pass overwrite: true to replace it",
        )
    return dest


def write_file(dest: Path, data: bytes) -> dict[str, Any]:
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return {
        "path": str(dest),
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


# -- Patches -------------------------------------------------------------------


def apply_patch(
    stored: Any, patch: dict[str, Any], rules: dict[str, Any], prefix: str
) -> dict[str, Any]:
    """Apply *patch* to *stored* by the rules of the protocol file's ``patches``."""
    out = copy.deepcopy(stored) if isinstance(stored, dict) else {}
    for key, value in patch.items():
        at = f"{prefix}.{key}"
        rule = rules.get(at, {"apply": "replace", "null": "refused"})
        if value is None:
            if rule["null"] != "clear":
                raise Fail(
                    "invalid",
                    "input.invalid",
                    f"Input validation failed at {at}",
                    path=at,
                )
            out.pop(key, None)
            continue
        old = out.get(key)
        same_tag = (
            rule["apply"] == "tag"
            and isinstance(old, dict)
            and old.get(rule["tag"]) == value.get(rule["tag"], old.get(rule["tag"]))
        )
        if isinstance(value, dict) and (rule["apply"] == "merge" or same_tag):
            out[key] = apply_patch(old, value, rules, at)
        else:
            out[key] = copy.deepcopy(value)
    return out


# -- The library -----------------------------------------------------------------


class Library:
    """The fake's in-memory library."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.projects: dict[str, dict[str, Any]] = {}
        self.models: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.lists: dict[str, dict[str, Any]] = {}
        self.list_files: dict[str, bytes] = {}
        self.requests: dict[tuple[str, str], tuple[Any, Any]] = {}
        self.calls: dict[str, int] = {}
        self.number = 0
        stamp = now()
        if "lists" in FLAGS:
            for name, count in (("Ray fan", 11), ("Measured beam", 2000)):
                data = list_file(
                    [f"0,0,-1.5e-2,{k},0,6.9e4,0,3.9948e1,1," for k in range(count)]
                )
                origin = name.lower().replace(" ", "-") + ".ifp.csv"
                entry = list_entry(name, data, count, origin)
                self.lists[entry["id"]] = entry
                self.list_files[entry["id"]] = data
        self.models[TEMPLATE_ID] = {
            "id": TEMPLATE_ID,
            "project_id": None,
            "name": "Einzel Lens",
            "description": "Three cylinder electrodes focus a 1 keV argon ion beam.",
            "params": template_params(),
            "preview": {"n_particles": None},
            "template": True,
            "geometry": template_geometry(),
            "notices": [],
            "created_at": stamp,
            "updated_at": stamp,
        }

    def get(self, table: dict[str, Any], kind: str, item_id: Any) -> dict[str, Any]:
        if item_id not in table:
            raise not_found(kind, item_id)
        return table[item_id]

    def project_out(self, p: dict[str, Any], counts: bool = False) -> dict[str, Any]:
        keys = ("id", "name", "description", "created_at", "updated_at")
        out = {k: p[k] for k in keys}
        if counts:
            out["n_models"] = sum(
                1 for m in self.models.values() if m["project_id"] == p["id"]
            )
        return out

    def model_out(self, m: dict[str, Any], counts: bool = False) -> dict[str, Any]:
        geometry = m["geometry"]
        out = {
            "id": m["id"],
            "project_id": m["project_id"],
            "name": m["name"],
            "description": m["description"],
            "params": m["params"],
            "preview": m["preview"],
            "symmetry": geometry["symmetry"] if geometry else None,
            "template": m["template"],
            "created_at": m["created_at"],
            "updated_at": m["updated_at"],
            "revision": model_revision(m),
            "notices": m["notices"],
        }
        if counts:
            runs = [r for r in self.runs.values() if r["model_id"] == m["id"]]
            latest = runs[-1] if runs else None
            out["n_runs"] = len(runs)
            out["latest_run_status"] = latest["status"] if latest else None
            out["latest_run_verdict_state"] = verdict_state(latest)
            out["latest_run_warning_summary"] = None
        return out

    def run_out(self, r: dict[str, Any], shape: str = "run") -> dict[str, Any]:
        keys = [
            "id",
            "model_id",
            "number",
            "status",
            "unit_fields",
            "params",
            "kind",
            "error",
            "created_at",
            "started_at",
            "ended_at",
            "files_deleted_at",
            "mechanics",
            "solver_commit",
            "app_version",
            "parent_run_id",
            "note",
            "reproduce_run_id",
            "limits",
            "reproduction",
            "solver",
        ]
        out = {k: r[k] for k in keys}
        result = r["_result"]
        if shape == "detail":
            out |= {
                "symmetry": "axisymmetric",
                "verdict": result["verdict"] if result else None,
                "result_state": r["result_state"],
                "lends_field": r["status"] == "completed" and not r["files_deleted_at"],
                "warning_summary": warning_summary(result),
                "trajectory_limit": None,
                "geometry_edited": False,
                "field_solve_time_s": 0.09 if r["status"] == "completed" else None,
                "size_bytes": 4096,
                "log_size_bytes": 0,
            }
        if shape == "entry":
            out |= {
                "verdict_state": verdict_state(r),
                "result_state": r["result_state"],
                "warning_summary": warning_summary(result),
                "n_launched": result["summary"]["n_launched"] if result else None,
                "n_transmitted": result["summary"]["n_transmitted"] if result else None,
                "changes": None,
                "model_name": self.models[r["model_id"]]["name"],
            }
        return out


def revision_of(value: Any) -> str:
    text = json.dumps(value, sort_keys=True).encode("utf-8")
    return hashlib.sha256(text).hexdigest()[:32]


def model_revision(m: dict[str, Any]) -> str:
    return revision_of([m[k] for k in ("name", "description", "params", "geometry")])


def at_revision(m: dict[str, Any], inp: dict[str, Any]) -> None:
    expected = inp.get("expected_revision")
    if expected is not None and expected != model_revision(m):
        raise stale()


def editable_model(model_id: Any) -> dict[str, Any]:
    m = LIB.get(LIB.models, "model", model_id)
    if m["template"]:
        raise Fail(
            "forbidden",
            "model.read_only",
            f"{m['name']} is a built-in template: clone it to change it",
            data={"id": m["id"]},
        )
    return m


def page(items: list[Any], inp: dict[str, Any]) -> dict[str, Any]:
    limit = inp.get("limit", 25)
    offset = inp.get("offset", 0)
    end = offset + limit
    return {
        "items": items[offset:end],
        "total": len(items),
        "next_offset": end if end < len(items) else None,
    }


def matches(text: str, inp: dict[str, Any]) -> bool:
    search = inp.get("search")
    return search is None or search.lower() in text.lower()


def once(path: str, inp: dict[str, Any], make: Any) -> Any:
    """Answer a repeated ``client_request_id`` with the first answer."""
    key = inp.get("client_request_id")
    if key is None:
        return make()
    body = {k: v for k, v in inp.items() if k != "client_request_id"}
    seen = LIB.requests.get((path, key))
    if seen is not None:
        if seen[0] != body:
            raise Fail(
                "invalid",
                "input.invalid.request_id_reused",
                "client_request_id was sent before with a different input",
                path="client_request_id",
                data={"client_request_id": key},
            )
        return seen[1]
    value = make()
    LIB.requests[(path, key)] = (body, value)
    return value


# -- Runs --------------------------------------------------------------------


def verdict_state(run: dict[str, Any] | None) -> str | None:
    result = run["_result"] if run else None
    return result["verdict"]["state"] if result else None


def warning_summary(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not result or not result["warnings"]:
        return None
    worst = result["warnings"][0]["severity"]
    return {"n_warnings": len(result["warnings"]), "worst_severity": worst}


def updated(run: dict[str, Any]) -> None:
    if "no-events" not in FLAGS:
        OUT.event("run.updated", {"run_id": run["id"]})


def run_groups(params: dict[str, Any]) -> list[dict[str, Any]]:
    """The enabled groups of a beam."""
    beam = params.get("beam") or {}
    return [g for g in beam.get("groups", []) if g.get("enabled", True)]


def group_particles(group: dict[str, Any]) -> int:
    source = group["source"]
    if source["kind"] == "particle_list":
        return int(source["particle_list"]["n_particles"])
    return int(source["n_particles"])


def run_seconds(run: dict[str, Any]) -> float:
    if "run-seconds" in FLAGS:
        return float(FLAGS["run-seconds"])
    return 0.2 + sum(map(group_particles, run_groups(run["params"]))) / 10_000


def statistics(launched: int, transmitted: int, fwhm: float) -> dict[str, Any]:
    std = fwhm / FWHM_PER_SIGMA
    some = transmitted > 0
    ends = {
        word: count
        for word, count in (
            ("passed_detector", transmitted),
            ("hit_electrode", launched - transmitted),
        )
        if count
    }
    return {
        "n_launched": launched,
        "n_transmitted": transmitted,
        "transmission": transmitted / launched if launched else 0.0,
        "launched_current_a": None,
        "transmitted_current_a": None,
        "net_transmitted_current_a": None,
        "exit_energy_mean_ev": 1000.0 if some else None,
        "exit_energy_std_ev": 0.0 if some else None,
        "exit_energy_fwhm_gaussian_ev": 0.0 if some else None,
        "spot_mean_m": 0.0 if some else None,
        "spot_std_m": std if some else None,
        "spot_fwhm_gaussian_m": fwhm if some else None,
        "spot_std_xyz_m": [std, std, 0.0] if some else None,
        "spot_radius_rms_m": std if some else None,
        "spot_radius_std_m": std / 2 if some else None,
        "tof_mean_s": 7.0e-7 if some else None,
        "tof_std_s": 1.0e-9 if some else None,
        "arrival_time_mean_s": 7.0e-7 if some else None,
        "arrival_time_std_s": 1.0e-9 if some else None,
        "n_particles_by_termination": ends,
    }


def invented_summary(run: dict[str, Any]) -> dict[str, Any]:
    """Made-up numbers: the spot is smallest at a focus voltage of -14 kV."""
    focus = next(
        (v for name, v in run["_voltages"].items() if "focus" in name.lower()), None
    )
    offset = 0.0 if focus is None else (focus + 14_000.0) / 1_000.0
    fwhm = 2.0e-5 + 1.5e-6 * offset * offset
    groups = [
        {"name": g["name"]}
        | statistics(group_particles(g), group_particles(g) * 82 // 100, fwhm)
        for g in run_groups(run["params"])
    ]
    launched = sum(g["n_launched"] for g in groups)
    transmitted = sum(g["n_transmitted"] for g in groups)
    return statistics(launched, transmitted, fwhm) | {
        "symmetry": "axisym",
        "transmission_curve": None,
        "spot_axes": None,
        "groups": groups,
    }


def histogram(count: int, low: float, high: float, bins: int) -> Any:
    if count == 0:
        return None
    if low == high:
        return {
            "n_particles": count,
            "min": low,
            "max": high,
            "mean": low,
            "bins": [count],
        }
    filled = [count // bins] * bins
    filled[-1] += count - sum(filled)
    return {
        "n_particles": count,
        "min": low,
        "max": high,
        "mean": (low + high) / 2,
        "bins": filled,
    }


def histograms(stats: dict[str, Any]) -> dict[str, Any]:
    launched, transmitted = stats["n_launched"], stats["n_transmitted"]
    return {
        "source_energy_ev": histogram(launched, 1000.0, 1000.0, 30),
        "exit_energy_ev": histogram(transmitted, 1000.0, 1000.0, 30),
        "exit_position_m": histogram(transmitted, -1.0e-4, 1.0e-4, 25),
        "exit_tof_s": histogram(transmitted, 6.9e-7, 7.1e-7, 30),
        "exit_radius_m": histogram(transmitted, 0.0, 1.0e-4, 25),
        "exit_arrival_time_s": None,
    }


UNFINISHED = "Some particles were still in flight at the maximum flight time."
VERDICTS: dict[str, tuple[list[Any], list[Any]]] = {
    "usable": ([], []),
    "usable_with_warnings": (
        [{"reason": "result.warning.particles_unfinished", "message": UNFINISHED}],
        [
            {
                "reason": "unfinished_particles",
                "severity": "caution",
                "message": UNFINISHED,
                "source": "app",
            }
        ],
    ),
}
NOT_WITHIN_TOLERANCE = (
    [
        {
            "reason": "result.not_within_tolerance.space_charge",
            "message": "The space-charge iteration did not reach its tolerance.",
        }
    ],
    [
        {
            "reason": "space_charge_not_within_tolerance",
            "severity": "severe",
            "message": "The space-charge field is not within tolerance: "
            "this result is a diagnostic.",
            "source": "app",
        }
    ],
)


def verdict_flag() -> str:
    if "run-not-within-tolerance" in FLAGS:
        return "not_usable"
    return FLAGS.get("verdict", "usable")


def make_result(run: dict[str, Any]) -> dict[str, Any]:
    summary = invented_summary(run)
    state = verdict_flag()
    reasons, warnings = VERDICTS.get(state, NOT_WITHIN_TOLERANCE)
    groups = [{"name": g["name"]} | histograms(g) for g in summary["groups"]]
    return {
        "id": "res-" + run["id"],
        "run_id": run["id"],
        "summary": summary,
        "distributions": histograms(summary) | {"groups": groups},
        "solver_metadata": {"kind": "fake"},
        "termination_counts": {
            "n_particles_by_termination": summary["n_particles_by_termination"]
        },
        "warnings": warnings,
        "detector": {
            "detector_plane_z": 0.02,
            "detector_plane": None,
            "slit": None,
            "slit_at_last_point": False,
        },
        "size_bytes": 2048,
        "verdict": {"state": state, "reasons": reasons},
        "quantities": None,
        "particle_ends": {"all": None, "groups": []},
        "layout": None,
        "created_at": now(),
    }


def run_worker(run: dict[str, Any]) -> None:
    with LIB.lock:
        if run["status"] == "queued":
            run["status"] = "running"
            run["started_at"] = now()
    updated(run)
    OUT.event(
        "run.solver_started", {"run_id": run["id"], "started_at": run["started_at"]}
    )
    deadline = time.monotonic() + run_seconds(run)
    while time.monotonic() < deadline and not run["_stop"].is_set():
        run["_stop"].wait(0.02)
    exit_code: int | None = 0
    signal_number: int | None = None
    with LIB.lock:
        if run["status"] not in ACTIVE:
            exit_code, signal_number = None, 9
        elif "run-fails" in FLAGS:
            exit_code = 1
            run["status"] = "failed"
            run["error"] = Fail(
                "internal", "run.failed.solver_error", "the beam left the domain"
            ).body
        else:
            run["status"] = "completed"
            run["mechanics"] = "relativistic"
            if run["kind"] == "field_only":
                run["result_state"] = "not_requested"
            elif "result-missing" in FLAGS:
                run["result_state"] = "missing"
            else:
                run["_result"] = make_result(run)
                run["result_state"] = "available"
        run["ended_at"] = run["ended_at"] or now()
    OUT.event(
        "run.solver_exited",
        {
            "run_id": run["id"],
            "exit_code": exit_code,
            "signal": signal_number,
            "started_at": run["started_at"],
            "ended_at": run["ended_at"],
        },
    )
    updated(run)


def stop_run(run: dict[str, Any], status: str, error: Any = None) -> None:
    """End an active run now, as a cancel or an engine stop does."""
    with LIB.lock:
        if run["status"] not in ACTIVE:
            return
        run["status"] = status
        run["error"] = error
        run["ended_at"] = now()
    run["_stop"].set()


def ended_run(inp: dict[str, Any], *, result: bool) -> dict[str, Any]:
    """A run that is completed and still has its files."""
    run = LIB.get(LIB.runs, "run", inp["id"])
    if run["status"] != "completed":
        raise Fail(
            "conflict",
            "run.wrong_state.not_completed",
            f"Run {run['number']} is {run['status']}; only a completed run has "
            "results to export",
            data={"status": run["status"]},
        )
    if run["files_deleted_at"] is not None:
        raise Fail(
            "conflict",
            "run.wrong_state.files_deleted",
            f"The files of run {run['number']} were deleted",
        )
    if result and run["result_state"] == "missing":
        raise Fail(
            "conflict",
            "run.wrong_state.result_missing",
            f"Run {run['number']} has no result",
        )
    if result and run["_result"] is None:
        raise Fail(
            "conflict",
            "run.wrong_state.result_not_requested",
            f"Run {run['number']} solved a field only, so it has no result",
        )
    return run


def export_notes(run: dict[str, Any]) -> list[str]:
    if verdict_state(run) not in (None, "usable", "usable_with_warnings"):
        return [f"The result of run {run['number']} is not usable as a measurement."]
    return []


def result_document(run: dict[str, Any]) -> bytes:
    body = {"summary": run["_result"]["summary"], "run_id": run["id"]}
    return json.dumps(body, indent=1).encode("utf-8")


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
    for index, stats in enumerate(run["_result"]["summary"]["groups"]):
        for k in range(stats["n_launched"]):
            passed = k < stats["n_transmitted"]
            word = "passed_detector" if passed else "hit_electrode"
            if passed or not only_transmitted:
                lines.append(
                    f"{particle},{index},{word},{int(passed)},"
                    "0e0,0e0,2e-2,0e0,0e0,6.9e4,7e-7,0e0,7e-7,3.9948e1,1,"
                )
            particle += 1
    return ("\n".join(lines) + "\n").encode("utf-8")


def continuation_list(run: dict[str, Any]) -> bytes:
    """The transmitted particles of a run as a particle list file."""
    count = run["_result"]["summary"]["n_transmitted"]
    return list_file(
        [f"{k}e-6,0,2e-2,0,0,6.9e4,7e-7,3.9948e1,1," for k in range(count)]
    )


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
    """An invented field file: zeros in NumPy's .npz layout, with meta.json."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in ("unit_phi", "unit_er", "unit_ez"):
            archive.writestr(f"{name}.npy", _npy((4, 6)))
        meta = {"format": "ionforge-field", "format_version": 1, "kind": "fake"}
        archive.writestr("meta.json", json.dumps(meta))
    return buffer.getvalue()


def electrode_voltages(m: dict[str, Any]) -> dict[str, Any]:
    electrodes = (m["geometry"] or {}).get("electrodes", [])
    return {e["name"]: e["voltage_v"] for e in electrodes}


def scene_reply(m: dict[str, Any], written: dict[str, Any]) -> dict[str, Any]:
    return written | {
        "electrodes": [
            {"name": name, "voltage_v": volts, "n_triangles": 1024}
            for name, volts in electrode_voltages(m).items()
        ],
        "bounds_m": None,
        "notes": [],
    }


def check_beam(params: Any) -> None:
    """Refuse a beam group whose particle list is not in the library."""
    stored = {entry["sha256"]: entry for entry in LIB.lists.values()}
    for group in run_groups(params or {}):
        source = group["source"]
        if source["kind"] == "particle_list":
            ref = source["particle_list"]
            entry = stored.get(ref["sha256"])
            if entry is None or entry["n_particles"] != ref["n_particles"]:
                raise Fail(
                    "not_found",
                    "library.not_found.particle_list",
                    f"Group {group['name']!r}: the particle list is not in the library",
                    data={"kind": "particle_list", "id": ref["sha256"]},
                )


def start_refusal(m: dict[str, Any], inp: dict[str, Any]) -> Fail | None:
    """The error ``runs.start`` gives for this input, or ``None``."""
    if m["template"]:
        return Fail(
            "forbidden",
            "model.read_only",
            "Templates are read-only.",
            hint="Copy the template first.",
            path="model_id",
            data={"id": m["id"]},
        )
    if inp.get("expected_revision") not in (None, model_revision(m)):
        return stale()
    if m["geometry"] is None:
        return Fail(
            "invalid",
            "model.check_failed.geometry_missing",
            "The model has no geometry",
        )
    missing = sorted(n for n, v in electrode_voltages(m).items() if v is None)
    if missing:
        return Fail(
            "invalid",
            "model.check_failed.voltage_missing",
            f"No voltage on {', '.join(missing)}",
            data={"names": missing},
        )
    if inp.get("kind") == "trace_only" and not inp.get("parent_run_id"):
        return Fail(
            "invalid",
            "input.invalid.missing_key",
            "kind=trace_only requires parent_run_id",
            path="parent_run_id",
        )
    return None


def check_parent(m: dict[str, Any], parent_id: str) -> None:
    def refusal(reason: str, message: str) -> Fail:
        return Fail(
            "conflict",
            f"field.not_reusable.{reason}",
            message,
            path="parent_run_id",
            data={"parent_run_id": parent_id},
        )

    parent = LIB.runs.get(parent_id)
    if parent is None:
        raise refusal("run_deleted", "Parent solve run not found")
    if parent["model_id"] != m["id"]:
        raise refusal(
            "parent_other_model",
            "The parent run belongs to another model: its field cannot be reused.",
        )
    if parent["status"] != "completed":
        raise refusal(
            "parent_not_completed",
            f"The parent run is {parent['status']}, not completed: its field "
            "cannot be reused.",
        )


def new_run(m: dict[str, Any], inp: dict[str, Any]) -> dict[str, Any]:
    refusal = start_refusal(m, inp)
    if refusal is not None:
        raise refusal
    params = m["params"]
    voltages = electrode_voltages(m)
    kind = inp.get("kind", "full")
    parent_id = inp.get("parent_run_id")
    reproduce_id = inp.get("reproduce_run_id")
    reproduction = None
    if reproduce_id is not None:
        if {"params", "kind", "parent_run_id", "expected_revision"} & set(inp):
            raise Fail(
                "invalid",
                "input.invalid.inconsistent",
                "Pass either params, kind or parent_run_id, or reproduce_run_id, "
                "not both",
                path="reproduce_run_id",
                data={"keys": ["reproduce_run_id"]},
            )
        earlier = LIB.get(LIB.runs, "run", reproduce_id)
        params, voltages = earlier["params"], earlier["_voltages"]
        kind, parent_id = earlier["kind"], earlier["parent_run_id"]
        reproduction = {
            "run_id": earlier["id"],
            "solver_build": "same",
            "sampler": "same",
            "limits": "same",
        }
    elif parent_id is not None:
        check_parent(m, parent_id)
    if "params" in inp:
        rules = SPEC["patches"]["runs.start"]
        params = apply_patch(params, inp["params"], rules, "params")
    check_beam(params)
    LIB.number += 1
    run = {
        "id": "run-" + uuid.uuid4().hex[:12],
        "model_id": m["id"],
        "number": LIB.number,
        "status": "queued",
        "unit_fields": True,
        "params": params,
        "kind": kind,
        "error": None,
        "created_at": now(),
        "started_at": None,
        "ended_at": None,
        "files_deleted_at": None,
        "mechanics": None,
        "solver_commit": SOLVER,
        "app_version": APP_VERSION,
        "parent_run_id": parent_id,
        "note": None,
        "reproduce_run_id": reproduce_id,
        "limits": {"max_wall_time_s": None},
        "reproduction": reproduction,
        "solver": {"kind": "bem_axisym", "outer_boundary": {"kind": "open"}},
        "result_state": None,
        "_voltages": dict(voltages),
        "_result": None,
        "_stop": threading.Event(),
    }
    LIB.runs[run["id"]] = run
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    run["_worker"] = worker
    worker.start()
    return run


LIB = Library()


# -- Procedures ----------------------------------------------------------------


def check_input(path: str, inp: dict[str, Any]) -> None:
    """Refuse an input that the protocol file refuses, as the engine does."""
    schema = SPEC["procedures"][path]["input"]
    unknown = sorted(k.removeprefix("$.") for k in undeclared_keys(inp, schema))
    if unknown:
        word = "key" if len(unknown) == 1 else "keys"
        raise Fail(
            "invalid",
            "input.unknown_key",
            f"Unknown {word}: {', '.join(unknown)}",
            path=unknown[0],
        )
    found = errors(inp, schema)
    if found:
        at = found[0].split(":", 1)[0].removeprefix("$").removeprefix(".")
        raise Fail(
            "invalid",
            "input.invalid",
            f"Input validation failed at {at}" if at else "Input validation failed",
            path=at or None,
        )


def hello() -> dict[str, Any]:
    if "hello-file" in FLAGS:
        return json.loads(Path(FLAGS["hello-file"]).read_text(encoding="utf-8"))
    value = {
        "protocol": int(FLAGS.get("protocol", SPEC["protocol"])),
        "protocol_minor": SPEC["protocol_minor"],
        "capabilities": sorted([*SPEC["procedures"], "engine.hello"]),
        "protocol_sha256": FLAGS.get("hash")
        or hashlib.sha256(PROTOCOL_BYTES).hexdigest(),
        "app_version": APP_VERSION,
        "solver": SOLVER,
    }
    if "no-hash" in FLAGS:
        del value["protocol_sha256"]
    return value


def test_procedure(path: str, inp: dict[str, Any]) -> Any:
    if path == "fake.echo":
        return inp
    if path == "fake.sleep":
        time.sleep(float(inp.get("seconds", 0)))
        return inp.get("value")
    if path == "fake.big":
        return "x" * int(inp["chars"])
    if path == "fake.error":
        raise Fail(
            inp["code"],
            inp.get("reason", "input.invalid"),
            inp.get("message", "failed"),
            hint=inp.get("hint"),
            path=inp.get("path"),
            data=inp.get("data"),
            also=inp.get("also"),
        )
    if path == "fake.crash":
        OUT.err("[engine] the fake engine crashed on purpose")
        os._exit(EXIT["unclean"])
    if path == "fake.noise":
        OUT.raw(b"this line is not JSON\n")
        noise = Fail("invalid", "input.invalid.not_json", "not JSON")
        OUT.line({"id": None, "ok": False, "error": noise.body})
        return "after noise"
    if path == "fake.spawn":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        return child.pid
    with LIB.lock:
        return dict(LIB.calls)


def handle(path: str, inp: Any) -> Any:
    if not isinstance(inp, dict):
        raise Fail("invalid", "input.invalid", "input must be an object")
    with LIB.lock:
        LIB.calls[path] = LIB.calls.get(path, 0) + 1
    if path == "engine.hello":
        return hello()
    if path in ("fake.echo", "fake.sleep", "fake.big", "fake.error", "fake.crash"):
        return test_procedure(path, inp)
    if path in ("fake.noise", "fake.spawn", "fake.stats"):
        return test_procedure(path, inp)
    if path not in SPEC["procedures"]:
        raise Fail(
            "not_found",
            "procedure.unknown",
            f"unknown procedure: {path}",
            data={"procedure": path},
        )
    check_input(path, inp)
    if path == "runs.cancel":
        run = LIB.get(LIB.runs, "run", inp["id"])
        stop_run(run, "cancelled")
        run["_worker"].join(5)
        return LIB.run_out(run)
    with LIB.lock:
        for table in (PROJECTS, MODELS, RUNS, FILES, LISTS):
            if path in table:
                return table[path](inp)
    raise Fail("internal", "engine.internal", f"the fake has no {path}")


def projects_create(inp: dict[str, Any]) -> Any:
    def create() -> Any:
        stamp = now()
        p = {
            "id": "prj-" + uuid.uuid4().hex[:12],
            "name": inp["name"],
            "description": inp.get("description"),
            "created_at": stamp,
            "updated_at": stamp,
        }
        LIB.projects[p["id"]] = p
        return LIB.project_out(p)

    return once("projects.create", inp, create)


def projects_list(inp: dict[str, Any]) -> Any:
    items = [
        LIB.project_out(p)
        for p in reversed(LIB.projects.values())
        if matches(p["name"], inp)
    ]
    return page(items, inp)


def projects_update(inp: dict[str, Any]) -> Any:
    p = LIB.get(LIB.projects, "project", inp["id"])
    for key in ("name", "description"):
        if key in inp:
            p[key] = inp[key]
    p["updated_at"] = now()
    return LIB.project_out(p)


def projects_delete(inp: dict[str, Any]) -> Any:
    LIB.get(LIB.projects, "project", inp["id"])
    if any(m["project_id"] == inp["id"] for m in LIB.models.values()):
        raise Fail(
            "conflict",
            "library.in_use.project_not_empty",
            "The project still holds models",
            data={"kind": "project", "id": inp["id"], "used_by": []},
        )
    del LIB.projects[inp["id"]]
    return {"deleted": True}


PROJECTS = {
    "projects.create": projects_create,
    "projects.list": projects_list,
    "projects.get": lambda inp: LIB.project_out(
        LIB.get(LIB.projects, "project", inp["id"]), True
    ),
    "projects.update": projects_update,
    "projects.delete": projects_delete,
}


def models_list(inp: dict[str, Any]) -> Any:
    template = inp.get("template", False)
    items = [
        LIB.model_out(m)
        for m in LIB.models.values()
        if m["template"] == template
        and inp.get("project_id") in (None, m["project_id"])
        and matches(m["name"], inp)
    ]
    return page(items, inp)


def models_create(path: str, inp: dict[str, Any]) -> Any:
    def create() -> Any:
        LIB.get(LIB.projects, "project", inp["project_id"])
        if path == "models.copy":
            source = LIB.get(LIB.models, "model", inp["template_id"])
            geometry, params = source["geometry"], source["params"]
        else:
            geometry, params = inp.get("geometry"), inp.get("params", {})
            check_beam(params)
        stamp = now()
        m = {
            "id": "mdl-" + uuid.uuid4().hex[:12],
            "project_id": inp["project_id"],
            "name": inp["name"],
            "description": inp.get("description"),
            "params": copy.deepcopy(params),
            "preview": {"n_particles": None},
            "template": False,
            "geometry": copy.deepcopy(geometry),
            "notices": [],
            "created_at": stamp,
            "updated_at": stamp,
        }
        LIB.models[m["id"]] = m
        return LIB.model_out(m)

    return once(path, inp, create)


def models_update(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    rules = SPEC["patches"]["models.update"]
    if "params" in inp:
        params = apply_patch(m["params"], inp["params"], rules, "params")
        check_beam(params)
        m["params"] = params
    if "preview" in inp:
        m["preview"] = apply_patch(m["preview"], inp["preview"], rules, "preview")
    for key in ("name", "description"):
        if key in inp:
            m[key] = inp[key]
    if "notices" in inp:
        kept = {n["kind"] for n in inp["notices"]}
        m["notices"] = [n for n in m["notices"] if n["kind"] in kept]
    m["updated_at"] = now()
    return LIB.model_out(m)


def models_set_params(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    check_beam(inp["params"])
    m["params"] = inp["params"]
    m["updated_at"] = now()
    return LIB.model_out(m)


def models_delete(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    runs = [r for r in LIB.runs.values() if r["model_id"] == m["id"]]
    if any(r["status"] in ACTIVE for r in runs):
        raise Fail(
            "conflict",
            "library.in_use.run_still_stopping",
            "A run of this model is still stopping. Try again in a moment.",
        )
    for run in runs:
        del LIB.runs[run["id"]]
    del LIB.models[m["id"]]
    return {"deleted": True}


def models_copy_run_inputs(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    run = LIB.get(LIB.runs, "run", inp["run_id"])
    electrodes = (m["geometry"] or {}).get("electrodes", [])
    missing = sorted(set(run["_voltages"]) - {e["name"] for e in electrodes})
    if missing:
        raise Fail(
            "invalid",
            "input.invalid.electrodes_differ",
            f"The model has no electrode named {', '.join(missing)}",
            data={"missing": missing},
        )
    m["params"] = copy.deepcopy(run["params"])
    for electrode in electrodes:
        electrode["voltage_v"] = run["_voltages"][electrode["name"]]
    m["updated_at"] = now()
    return LIB.model_out(m)


def models_check(inp: dict[str, Any]) -> Any:
    m = LIB.get(LIB.models, "model", inp["id"])
    refusal = start_refusal(m, inp)
    return {
        "refusal": None if refusal is None else refusal.body,
        "checks": [],
        "cost": None,
        "mesh": None,
        "field_inputs": None,
        "live": None,
    }


def models_get_geometry(inp: dict[str, Any]) -> Any:
    m = LIB.get(LIB.models, "model", inp["id"])
    geometry = m["geometry"]
    voltages = electrode_voltages(m)
    return {
        "revision": model_revision(m),
        "geometry": geometry,
        "size_bytes": len(json.dumps(geometry)) if geometry else 0,
        "n_vertices": len(geometry["vertices"]) if geometry else 0,
        "n_faces": len(geometry["faces"]) if geometry else 0,
        "n_electrodes": len(voltages),
        "electrodes_without_voltage": [n for n, v in voltages.items() if v is None],
    }


def models_set_geometry(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    m["geometry"] = inp["geometry"]
    if "params" in inp:
        m["params"] = inp["params"]
    m["updated_at"] = now()
    return LIB.model_out(m)


def models_set_voltage(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    electrodes = (m["geometry"] or {}).get("electrodes", [])
    name = inp.get("electrode_name")
    wanted = {name, inp.get("electrode_id")} - {None}
    found = [e for e in electrodes if e["name"] in wanted or e["id"] in wanted]
    if not found:
        names = ", ".join(e["name"] for e in electrodes)
        raise Fail(
            "not_found",
            "library.not_found",
            f'Electrode with name "{name}" (the model has: {names}) not found',
        )
    found[0]["voltage_v"] = inp["voltage_v"]
    m["updated_at"] = now()
    return {
        "revision": model_revision(m),
        "electrodes_without_voltage": [
            e["name"] for e in electrodes if e["voltage_v"] is None
        ],
    }


def models_import_geometry(inp: dict[str, Any]) -> Any:
    m = editable_model(inp["id"])
    at_revision(m, inp)
    source = source_path(inp["path"])
    geometry = copy.deepcopy(m["geometry"] or template_geometry())
    geometry["import_source"] = {
        "kind": "stl",
        "file_name": source.name,
        "unit_length_m": 0.001,
        "n_components": 1,
    }
    m["geometry"] = geometry
    m["updated_at"] = now()
    return LIB.model_out(m)


def models_export_file(inp: dict[str, Any]) -> Any:
    m = LIB.get(LIB.models, "model", inp["model_id"])
    include = inp.get("include", [])
    if "field" in include and "runs" not in include:
        raise Fail(
            "invalid", "input.invalid", "The field is only exported with the runs."
        )
    dest = dest_path(inp)
    body = {"fake_model_file": 1, "model": m}
    written = write_file(dest, base64.b64encode(json.dumps(body).encode("utf-8")))
    return {"path": written["path"], "size_bytes": written["size_bytes"]}


def models_import_file(inp: dict[str, Any]) -> Any:
    def make() -> Any:
        LIB.get(LIB.projects, "project", inp["project_id"])
        source = source_path(inp["path"])
        try:
            body = json.loads(base64.b64decode(source.read_bytes()))
        except ValueError:
            raise Fail(
                "invalid",
                "file.invalid.not_a_model_file",
                f"{source} is not a model file",
            ) from None
        m = dict(body["model"], id="mdl-" + uuid.uuid4().hex[:12])
        m.update(project_id=inp["project_id"], template=False)
        LIB.models[m["id"]] = m
        return {"imported": {"model_id": m["id"], "name": m["name"], "n_runs": 0}}

    return once("models.import_file", inp, make)


def models_export_scene(inp: dict[str, Any]) -> Any:
    m = LIB.get(LIB.models, "model", inp["id"])
    return scene_reply(m, write_file(dest_path(inp, ".glb"), b"glTF fake scene"))


MODELS = {
    "engine.get_protocol": lambda inp: SPEC,
    "models.list": models_list,
    "models.create": lambda inp: models_create("models.create", inp),
    "models.copy": lambda inp: models_create("models.copy", inp),
    "models.get": lambda inp: LIB.model_out(
        LIB.get(LIB.models, "model", inp["id"]), True
    ),
    "models.update": models_update,
    "models.set_params": models_set_params,
    "models.delete": models_delete,
    "models.copy_run_inputs": models_copy_run_inputs,
    "models.check": models_check,
    "models.get_geometry": models_get_geometry,
    "models.set_geometry": models_set_geometry,
    "models.set_voltage": models_set_voltage,
    "models.import_geometry": models_import_geometry,
    "models.export_scene": models_export_scene,
    "models.export_file": models_export_file,
    "models.import_file": models_import_file,
}


def runs_start(inp: dict[str, Any]) -> Any:
    def start() -> Any:
        m = LIB.get(LIB.models, "model", inp["model_id"])
        return LIB.run_out(new_run(m, inp))

    return once("runs.start", inp, start)


def runs_list(inp: dict[str, Any]) -> Any:
    def project_of(r: dict[str, Any]) -> Any:
        return LIB.models.get(r["model_id"], {}).get("project_id")

    runs = [
        r
        for r in reversed(LIB.runs.values())
        if inp.get("model_id") in (None, r["model_id"])
        and inp.get("project_id") in (None, project_of(r))
        and r["status"] in inp.get("statuses", [r["status"]])
        and matches(f"{r['number']} {r['note'] or ''}", inp)
    ]
    return page([LIB.run_out(r, "entry") for r in runs], inp)


def runs_update(inp: dict[str, Any]) -> Any:
    run = LIB.get(LIB.runs, "run", inp["id"])
    if "note" in inp:
        run["note"] = inp["note"]
    return LIB.run_out(run)


def ended(inp: dict[str, Any]) -> dict[str, Any]:
    run = LIB.get(LIB.runs, "run", inp["id"])
    if run["status"] in ACTIVE:
        raise Fail("conflict", "run.wrong_state.not_ended", "The run has not ended")
    return run


def runs_delete(inp: dict[str, Any]) -> Any:
    del LIB.runs[ended(inp)["id"]]
    return {"deleted": True}


def runs_delete_files(inp: dict[str, Any]) -> Any:
    run = ended(inp)
    run["files_deleted_at"] = now()
    if run["result_state"] == "available":
        run["result_state"] = "deleted"
        if "absent-results" in FLAGS:
            run["_result"] = None
    return LIB.run_out(run)


def runs_get_result(inp: dict[str, Any]) -> Any:
    run = LIB.get(LIB.runs, "run", inp["run_id"])
    if run["status"] in ACTIVE:
        raise Fail(
            "conflict",
            "run.wrong_state.not_completed",
            f"Run {run['number']} is {run['status']}; only a completed run has "
            "a result",
        )
    if run["result_state"] == "not_requested" and "absent-results" not in FLAGS:
        raise Fail(
            "conflict",
            "run.wrong_state.result_not_requested",
            f"Run {run['number']} solved a field only, so it has no result",
        )
    return page([run["_result"]] if run["_result"] else [], inp)


def runs_list_files(inp: dict[str, Any]) -> Any:
    run = LIB.get(LIB.runs, "run", inp["id"])
    if run["files_deleted_at"] is not None:
        raise Fail(
            "conflict",
            "run.wrong_state.files_deleted",
            f"The files of run {run['number']} were deleted",
        )
    field = {
        "name": "field",
        "media_type": "application/x-npz",
        "size_bytes": None,
        "sha256": None,
    }
    if not run["_result"]:
        return {"items": [field]}
    files = [
        ("result", "application/json", result_document(run)),
        ("state", "text/csv", state_table(run)),
    ]
    first, last = (
        {
            "name": name,
            "media_type": media_type,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for name, media_type, data in files
    )
    return {"items": [first, field, last]}


RUNS = {
    "runs.start": runs_start,
    "runs.get": lambda inp: LIB.run_out(LIB.get(LIB.runs, "run", inp["id"]), "detail"),
    "runs.list": runs_list,
    "runs.update": runs_update,
    "runs.delete": runs_delete,
    "runs.delete_files": runs_delete_files,
    "runs.get_result": runs_get_result,
    "runs.list_files": runs_list_files,
}


def runs_export_result(inp: dict[str, Any]) -> Any:
    run = ended_run(inp, result=True)
    written = write_file(dest_path(inp), result_document(run))
    return written | {"media_type": "application/json", "notes": export_notes(run)}


def runs_export_field(inp: dict[str, Any]) -> Any:
    ended_run(inp, result=False)
    written = write_file(dest_path(inp), field_archive())
    return written | {"media_type": "application/x-npz", "notes": []}


def runs_export_particles(inp: dict[str, Any]) -> Any:
    run = ended_run(inp, result=True)
    kind = inp["kind"]
    summary = run["_result"]["summary"]
    transmitted = summary["n_transmitted"]
    if kind != "final" and transmitted == 0:
        raise Fail(
            "conflict",
            "run.wrong_state.no_transmitted_particles",
            "The run has no transmitted particle to export",
        )
    dest = dest_path(inp)
    if kind == "continuation":
        data = continuation_list(run)
    else:
        data = state_table(run, only_transmitted=kind == "exit")
    count = summary["n_launched"] if kind == "final" else transmitted
    return write_file(dest, data) | {
        "kind": kind,
        "n_particles": count,
        "notes": export_notes(run),
    }


def runs_export_scene(inp: dict[str, Any]) -> Any:
    run = ended_run(inp, result=False)
    written = write_file(dest_path(inp, ".glb"), b"glTF fake scene")
    stored = run["_result"]["summary"]["n_launched"] if run["_result"] else 0
    shown = stored if inp.get("trajectories", True) else 0
    shown = min(shown, inp.get("max_trajectories", shown))
    return scene_reply(LIB.models[run["model_id"]], written) | {
        "trajectories": {
            "n_stored": stored,
            "n_written": shown,
            "n_points": 47 * shown,
        },
        "field": None,
        "notes": export_notes(run),
    }


FILES = {
    "runs.export_result": runs_export_result,
    "runs.export_field": runs_export_field,
    "runs.export_particles": runs_export_particles,
    "runs.export_scene": runs_export_scene,
}


def lists_import_file(inp: dict[str, Any]) -> Any:
    source = inp["path"]
    rows = read_list(source, inp.get("species"))
    data = list_file(rows)
    digest = hashlib.sha256(data).hexdigest()
    for entry in LIB.lists.values():
        if entry["sha256"] == digest:
            return {"particle_list": entry, "created": False}
    file_name = Path(source).name
    name = inp.get("name", file_name.removesuffix(".ifp.csv").removesuffix(".csv"))
    check_list_name(name)
    entry = list_entry(name, data, len(rows), file_name)
    LIB.lists[entry["id"]] = entry
    LIB.list_files[entry["id"]] = data
    return {"particle_list": entry, "created": True}


def lists_export_file(inp: dict[str, Any]) -> Any:
    entry = LIB.get(LIB.lists, "particle_list", inp["id"])
    return write_file(dest_path(inp), LIB.list_files[entry["id"]])


LISTS = {
    "particle_lists.list": lambda inp: page(list(LIB.lists.values()), inp),
    "particle_lists.get": lambda inp: LIB.get(LIB.lists, "particle_list", inp["id"]),
    "particle_lists.import_file": lists_import_file,
    "particle_lists.export_file": lists_export_file,
}


def serve_line(raw: bytes) -> None:
    if raw.endswith(b"\r\n"):
        crlf = Fail("invalid", "input.invalid", "request line ends with CRLF")
        OUT.line(_error(None, crlf))
        return
    try:
        request = json.loads(raw.rstrip(b"\n").decode("utf-8"))
        if not isinstance(request, dict) or not isinstance(request.get("path"), str):
            raise ValueError("not a request")
    except ValueError as exc:
        OUT.line(_error(None, Fail("invalid", "input.invalid.not_json", f"{exc}")))
        return
    request_id = request.get("id")
    with OUT.lock:
        OUT.record("in", request)
    if "flood" in FLAGS:
        for i in range(2000):
            OUT.err(f"[engine] noise line {i} " + "z" * 80)
        for _ in range(200):
            OUT.event("run.updated", {"run_id": "run-unrelated"})
    try:
        value = handle(request["path"], request.get("input", {}))
    except Fail as exc:
        OUT.line(_error(request_id, exc))
        return
    except Exception as exc:  # noqa: BLE001 - every failure must answer
        OUT.line(_error(request_id, Fail("internal", "engine.internal", repr(exc))))
        return
    if FLAGS.get("bad-reply") == request["path"]:
        value = {"unexpected": True}
    OUT.line({"id": request_id, "ok": True, "value": value})


def _error(request_id: Any, fail: Fail) -> Any:
    return {"id": request_id, "ok": False, "error": fail.body}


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
        active = [r for r in LIB.runs.values() if r["status"] in ACTIVE]
    interrupted = Fail(
        "internal",
        "run.failed.interrupted",
        "IonForge stopped before this run finished.",
    )
    for run in active:
        stop_run(run, "failed", interrupted.body)
    for run in active:
        run["_worker"].join(5)
    if "unclean" in FLAGS:
        OUT.err("[engine] a run did not stop in time")
        return EXIT["unclean"]
    return EXIT["clean"]


if __name__ == "__main__":
    sys.exit(main(sys.argv))
