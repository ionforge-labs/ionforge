"""Beam builders: wire form, refusals, seeds and the run override helper.

``data/wire_cases.json`` holds accepted beams (with the canonical form where
the input is not canonical) and refused beams with the path of the refused
value. ``data/beam.schema.json`` is the JSON Schema of the ``beam`` object.
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import deg
from ionforge.desktop.beam import (
    FWHM_PER_SIGMA,
    Asset,
    Beam,
    BeamError,
    Disk,
    Distribution,
    FixedEnergy,
    FixedTime,
    Frame,
    GaussianDirection,
    GaussianEnergy,
    GaussianPosition,
    GaussianTime,
    Group,
    Line,
    Parallel,
    ParticleListSource,
    Point,
    Rectangle,
    Separable,
    Species,
    Twiss,
    TwissPlane,
    UniformCone,
    UniformEnergy,
    UniformTime,
    beta_gamma,
    cartesian_product,
    ray_fan,
    replace_group,
    speed_from_energy,
    uniform_over_period,
)

DATA = Path(__file__).with_name("data")
CASES = json.loads((DATA / "wire_cases.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((DATA / "beam.schema.json").read_text(encoding="utf-8"))
ACCEPTED = {c["name"]: c for c in CASES["accepted"]}

# A small JSON Schema checker for the keywords the beam schema uses. The SDK
# has no JSON Schema library among its dependencies.


def _schema_errors(value: Any, schema: dict[str, Any], path: str = "beam") -> list[str]:
    if "$ref" in schema:
        name = schema["$ref"].removeprefix("#/$defs/")
        return _schema_errors(value, SCHEMA["$defs"][name], path)
    if "oneOf" in schema:
        matches = [s for s in schema["oneOf"] if not _schema_errors(value, s, path)]
        if len(matches) != 1:
            return [f"{path}: matches {len(matches)} of oneOf"]
        return []
    errors: list[str] = []
    kind = schema.get("type")
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    type_ok = {
        None: True,
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "boolean": isinstance(value, bool),
        "number": is_number,
        "integer": isinstance(value, int) and not isinstance(value, bool),
    }[kind]
    if not type_ok:
        return [f"{path}: not {kind}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: not {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: not in {schema['enum']}")
    if "not" in schema and not _schema_errors(value, schema["not"], path):
        errors.append(f"{path}: matches 'not'")
    if is_number:
        if "minimum" in schema and not value >= schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "maximum" in schema and not value <= schema["maximum"]:
            errors.append(f"{path}: above maximum")
        if "exclusiveMinimum" in schema and not value > schema["exclusiveMinimum"]:
            errors.append(f"{path}: not above exclusiveMinimum")
    if isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 1e9):
            errors.append(f"{path}: length")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: pattern")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 1e9):
            errors.append(f"{path}: item count")
        for i, item in enumerate(value):
            errors += _schema_errors(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key}")
        for key, item in value.items():
            if key in props:
                errors += _schema_errors(item, props[key], f"{path}.{key}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unknown {key}")
    return errors


def test_schema_checker_accepts_every_accepted_case_and_refuses_shape_errors() -> None:
    for case in CASES["accepted"]:
        assert _schema_errors(case["beam"], SCHEMA) == [], case["name"]
    refused = {c["name"]: c["beam"] for c in CASES["refused"]}
    for name in ("unknown-in-source", "seed-missing", "kind-unknown", "id"):
        assert _schema_errors(refused[name], SCHEMA), name


# Builders that make the accepted cases ------------------------------------

AR = Species(mass_u=39.948, charge_number=1)
AXIS_Z = Frame(origin_m=[0.0, 0.0, -0.015], axis=[0.0, 0.0, 1.0], u=[1.0, 0.0, 0.0])
DISK_GAUSSIAN = Separable(
    position=Disk(radius_m=0.0005), direction=GaussianDirection(slope_std=0.0148)
)
NARROW = GaussianEnergy(center_ev=1000.0, fwhm_ev=0.5)
AT_ZERO = FixedTime(value_s=0.0)
SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"


def dist(**changes: Any) -> Distribution:
    values: dict[str, Any] = {
        "species": AR,
        "n_particles": 1000,
        "seed": 42,
        "frame": AXIS_Z,
        "transverse": DISK_GAUSSIAN,
        "energy": NARROW,
        "time": AT_ZERO,
    }
    values.update(changes)
    return Distribution(**values)


def listed(sha: str = SHA, n: int = 5000, max_rows: int | None = None) -> Any:
    return ParticleListSource(
        particle_list=Asset(sha256=sha, n_particles=n), max_rows=max_rows
    )


def separable(position: Any, direction: Any) -> Separable:
    return Separable(position=position, direction=direction)


def ar_he_list() -> list[Group]:
    return [
        Group(name="Ar+", source=dist(current_a=1e-6)),
        Group(
            name="He+",
            source=dist(
                species=Species(mass_u=4.0026, charge_number=1),
                seed=7,
                transverse=separable(Point(), UniformCone(half_angle_rad=2.0 * deg)),
                energy=UniformEnergy(min_ev=900.0, max_ev=1100.0),
            ),
        ),
        Group(name="from file", source=listed(max_rows=4)),
    ]


def boundaries() -> list[Group]:
    each = 15625
    groups = [
        Group(
            name="β" * 32 + "é" * 31 + "水",
            source=dist(
                n_particles=each,
                seed=2**53 - 1,
                transverse=separable(Point(), GaussianDirection(slope_std=1.0)),
            ),
        ),
        Group(
            name="g01",
            source=dist(
                n_particles=each,
                seed=1,
                transverse=separable(Point(), UniformCone(half_angle_rad=90.0 * deg)),
            ),
        ),
        Group(
            name="g02",
            source=dist(
                n_particles=each,
                seed=2,
                frame=Frame(
                    origin_m=[0, 0, -0.015],
                    axis=[0, 0, 1],
                    u=[1.000000000001e-06, 0, 1],
                ),
            ),
        ),
        Group(
            name="g03",
            source=dist(n_particles=each, seed=3, time=FixedTime(value_s=1000)),
        ),
        Group(
            name="g04",
            source=dist(
                n_particles=each,
                seed=4,
                time=GaussianTime(center_s=-600.0, fwhm_s=100.0),
            ),
        ),
        Group(
            name="g05",
            source=dist(
                n_particles=each,
                seed=5,
                time=UniformTime(start_s=-1000.0, end_s=1000.0),
            ),
        ),
        Group(name="list at its particle_list", source=listed(n=each, max_rows=each)),
        Group(name="g07", source=dist(n_particles=each, seed=7, current_a=0.0)),
    ]
    groups += [
        Group(name=f"g{i:02d}", source=dist(n_particles=each, seed=i))
        for i in range(8, 64)
    ]
    return groups


REBUILD: dict[str, Callable[[], list[Group]]] = {
    "01-point-beam": lambda: [
        Group(
            name="beam",
            source=dist(
                species=Species(mass_u=40, charge_number=1),
                n_particles=50,
                frame=Frame(origin_m=[0.0005, 0, -0.015], axis=[0, 0, 1], u=[1, 0, 0]),
                transverse=separable(
                    Point(), GaussianDirection.from_fwhm_rad(2.0 * deg)
                ),
                energy=FixedEnergy(value_ev=1000),
            ),
        )
    ],
    "02-disk-gaussian": lambda: [Group(name="Ar+", source=dist(current_a=1e-6))],
    "03-line-2plus": lambda: [
        Group(
            name="Ar2+",
            source=dist(
                species=Species(mass_u=39.948, charge_number=2),
                frame=Frame(origin_m=[0, 0, -0.015], axis=[0, 0, 1], u=[0, 1, 0]),
                transverse=separable(
                    Line(half_extent_m=(0.001, 0.0, 0.0002)), Parallel()
                ),
                energy=FixedEnergy(value_ev=1000),
            ),
        )
    ],
    "04-rectangle-tilted": lambda: [
        Group(
            name="slab",
            source=dist(
                frame=Frame(
                    origin_m=[0.001, -0.002, -0.01],
                    axis=[0.3, -0.2, 2.0],
                    u=[1.5, 0.4, 0.1],
                ),
                transverse=separable(
                    Rectangle(half_width_u_m=0.002, half_width_v_m=0.0005),
                    GaussianDirection(slope_std=0.01),
                ),
            ),
        )
    ],
    "05-gaussian-position": lambda: [
        Group(
            name="blob",
            source=dist(
                transverse=separable(
                    GaussianPosition(std_u_m=0.0003, std_v_m=0.0002, std_w_m=0.0001),
                    Parallel(),
                )
            ),
        ),
        Group(
            name="sheet",
            source=dist(
                seed=43,
                transverse=separable(
                    GaussianPosition(std_u_m=0.0003, std_v_m=0.0), Parallel()
                ),
            ),
        ),
    ],
    "06-annulus-cone": lambda: [
        Group(
            name="annulus",
            source=dist(
                transverse=separable(
                    Disk(radius_m=0.0005, inner_radius_m=0.0002),
                    UniformCone(half_angle_rad=5 * deg),
                )
            ),
        ),
        Group(
            name="thin cone",
            source=dist(
                seed=43,
                transverse=separable(Point(), UniformCone(half_angle_rad=1e-7 * deg)),
            ),
        ),
    ],
    "07-twiss-gaussian": lambda: [
        Group(
            name="twiss",
            source=dist(
                transverse=Twiss(
                    profile="gaussian",
                    u=TwissPlane(alpha=0.5, beta_m=0.2, emittance_rms_m_rad=1e-6),
                    v=TwissPlane(alpha=0.5, beta_m=0.2, emittance_rms_m_rad=1e-6),
                )
            ),
        )
    ],
    "08-twiss-kv": lambda: [
        Group(
            name="kv",
            source=dist(
                transverse=Twiss(
                    profile="kv",
                    u=TwissPlane.from_edge(
                        alpha=1.2, beta_m=0.5, emittance_edge_m_rad=8e-6
                    ),
                    v=TwissPlane(alpha=-0.3, beta_m=0.1, emittance_rms_m_rad=5e-7),
                )
            ),
        )
    ],
    "09-revolve": lambda: [
        Group(
            name="ring",
            source=dist(
                frame=Frame(
                    origin_m=[0.001, 0, -0.015], axis=[0, 0.05, 1], u=[1, 0, 0]
                ),
                revolve=True,
                transverse=separable(Point(), Parallel()),
                energy=FixedEnergy(value_ev=1000),
            ),
        )
    ],
    "10-groups-and-list": ar_he_list,
    "10r-groups-reordered": lambda: list(reversed(ar_he_list())),
    "11-list-only": lambda: [Group(name="from file", source=listed())],
    "12-time": lambda: [
        Group(name="window", source=dist(time=UniformTime(start_s=-1e-6, end_s=1e-6))),
        Group(
            name="early",
            source=dist(seed=43, time=GaussianTime(center_s=-2e-6, fwhm_s=1e-7)),
        ),
    ],
    "13-defaults-absent": lambda: [
        Group(
            name="defaults",
            source=dist(
                n_particles=10,
                seed=None,
                frame=Frame(origin_m=[-0.0, 0, -0.015], axis=[0, 0, 1], u=[1, 0, 0]),
                transverse=separable(Disk(radius_m=0.0005), Parallel()),
                energy=FixedEnergy(value_ev=1000),
                time=FixedTime(value_s=-0.0),
            ),
        ),
        Group(
            name="blob",
            source=dist(
                n_particles=10,
                seed=None,
                transverse=separable(
                    GaussianPosition(std_u_m=0.0001, std_v_m=0.0001), Parallel()
                ),
                energy=FixedEnergy(value_ev=1000),
            ),
        ),
    ],
    "14a-boundaries": boundaries,
    "14b-n-particles-max": lambda: [
        Group(name="big", source=dist(n_particles=1_000_000))
    ],
    "14c-wasm-max": lambda: [
        Group(name="beam", source=dist(n_particles=996)),
        Group(name="list", source=listed(max_rows=4)),
    ],
    "14d-particle_list-max": lambda: [Group(name="list", source=listed(n=1_000_000))],
    "15-spot-normal-planar": lambda: [
        Group(
            name="beam",
            source=dist(frame=Frame(origin_m=[0, 0, 0], axis=[1, 0, 0], u=[0, 1, 0])),
        )
    ],
    "16-sc-currents": lambda: [
        Group(name="Ar+", source=dist(current_a=1e-6)),
        Group(name="tracer", source=dist(seed=7, current_a=0)),
        Group(name="list", source=listed()),
    ],
    "17-charge-ends": lambda: [
        Group(
            name="max",
            source=dist(species=Species(mass_u=1, charge_number=2**31 - 1)),
        ),
        Group(
            name="min",
            source=dist(seed=7, species=Species(mass_u=1, charge_number=-(2**31))),
        ),
        Group(
            name="electron",
            source=dist(
                seed=8,
                species=Species(mass_u=0.000548579909065, charge_number=-1),
            ),
        ),
    ],
    "18-counts-one": lambda: [
        Group(name="one", source=dist(n_particles=1)),
        Group(name="one row", source=listed(n=1)),
        Group(
            name="first row",
            source=listed(
                sha="60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
                n=5,
                max_rows=1,
            ),
        ),
    ],
    "19-time-negative-end": lambda: [
        Group(name="early", source=dist(time=FixedTime(value_s=-1000)))
    ],
}


def _canonical(case: dict[str, Any]) -> dict[str, Any]:
    return case.get("canonical", case["beam"])


def _has_negative_zero(value: Any) -> bool:
    if isinstance(value, float):
        return value == 0.0 and math.copysign(1.0, value) < 0
    if isinstance(value, dict):
        return any(_has_negative_zero(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_negative_zero(v) for v in value)
    return False


def test_every_accepted_case_has_a_rebuild() -> None:
    assert set(REBUILD) == set(ACCEPTED)


@pytest.mark.parametrize("name", sorted(REBUILD))
def test_builders_rebuild_each_accepted_case(name: str) -> None:
    wire = Beam(REBUILD[name]()).to_wire()
    expected = _canonical(ACCEPTED[name])
    assert wire == expected
    assert json.dumps(wire, sort_keys=True) == json.dumps(expected, sort_keys=True)
    assert not _has_negative_zero(wire)
    assert _schema_errors(wire, SCHEMA) == []


@pytest.mark.parametrize("name", sorted(ACCEPTED))
def test_from_wire_reads_each_accepted_case_to_its_canonical_form(name: str) -> None:
    case = ACCEPTED[name]
    assert Beam.from_wire(case["beam"]).to_wire() == _canonical(case)


@pytest.mark.parametrize(
    "case", CASES["refused"], ids=[c["name"] for c in CASES["refused"]]
)
def test_from_wire_refuses_each_refused_case_at_its_path(case: dict[str, Any]) -> None:
    with pytest.raises(BeamError) as info:
        Beam.from_wire(case["beam"])
    assert info.value.path == case["path"]


def test_every_kind_validates_against_the_schema() -> None:
    positions = [
        Point(),
        Line(half_extent_m=[0.001, 0, 0]),
        Disk(radius_m=1e-3, inner_radius_m=2e-4),
        Rectangle(half_width_u_m=1e-3, half_width_v_m=2e-3),
        GaussianPosition(std_u_m=1e-4, std_v_m=2e-4, std_w_m=3e-4),
    ]
    directions = [
        Parallel(),
        GaussianDirection(slope_std=0.01),
        UniformCone(half_angle_rad=3 * deg),
    ]
    energies = [
        FixedEnergy(value_ev=100),
        UniformEnergy(min_ev=90, max_ev=110),
        GaussianEnergy(center_ev=100, fwhm_ev=1),
    ]
    times = [
        FixedTime(value_s=0),
        UniformTime(start_s=0, end_s=1e-6),
        GaussianTime(center_s=0, fwhm_s=1e-9),
    ]
    plane = TwissPlane(alpha=0.0, beta_m=1.0, emittance_rms_m_rad=1e-6)
    transverses: list[Any] = [
        separable(p, d) for p in positions for d in directions
    ] + [
        Twiss(profile="gaussian", u=plane, v=plane),
        Twiss(
            profile="kv",
            u=TwissPlane.from_edge(alpha=1, beta_m=1, emittance_edge_m_rad=4e-6),
            v=plane,
        ),
    ]
    groups = [
        Group(
            name=f"t{i}",
            source=dist(
                n_particles=10,
                seed=None,
                transverse=t,
                energy=energies[i % 3],
                time=times[i % 3],
                current_a=None if i % 2 else 1e-9,
                revolve=i == 0,
            ),
        )
        for i, t in enumerate(transverses)
    ]
    groups += [
        Group(name="list", source=listed()),
        Group(name="list part", source=listed(max_rows=10)),
    ]
    wire = Beam(groups).to_wire()
    assert _schema_errors(wire, SCHEMA) == []
    kinds = {
        (g["source"].get("transverse", {}).get("kind"), g["source"]["kind"])
        for g in wire["groups"]
    }
    assert ("separable", "distribution") in kinds
    assert ("twiss", "distribution") in kinds
    assert (None, "particle_list") in kinds


# Output rule ---------------------------------------------------------------


def test_defaults_are_written_and_unset_keys_are_left_out() -> None:
    wire = Beam(
        [
            Group(
                name="a",
                source=dist(
                    transverse=separable(Disk(radius_m=1e-3), Parallel()),
                    current_a=None,
                ),
            ),
            Group(
                name="b",
                source=dist(
                    transverse=separable(
                        GaussianPosition(std_u_m=1e-4, std_v_m=1e-4), Parallel()
                    )
                ),
            ),
            Group(name="c", source=listed()),
        ]
    ).to_wire()
    a, b, c = (g["source"] for g in wire["groups"])
    assert a["revolve"] is False
    assert a["transverse"]["position"]["inner_radius_m"] == 0.0
    assert b["transverse"]["position"]["std_w_m"] == 0.0
    assert "current_a" not in a
    assert "max_rows" not in c
    assert "null" not in json.dumps(wire)


def test_a_current_of_zero_is_written() -> None:
    wire = Group(name="tracer", source=dist(current_a=0)).to_wire()
    assert wire["source"]["current_a"] == 0.0


def test_none_is_refused_where_a_key_cannot_be_unset() -> None:
    with pytest.raises(BeamError) as info:
        Disk(radius_m=1e-3, inner_radius_m=None)  # type: ignore[arg-type]
    assert info.value.path == "inner_radius_m"
    with pytest.raises(BeamError) as info:
        dist(revolve=None)
    assert info.value.path == "revolve"


def test_integers_refuse_floats_and_booleans() -> None:
    with pytest.raises(BeamError, match="n_particles"):
        dist(n_particles=10.0)
    with pytest.raises(BeamError, match="charge_number"):
        Species(mass_u=1, charge_number=True)
    with pytest.raises(BeamError, match="seed"):
        dist(seed=1.0)


# Range refusals ------------------------------------------------------------

REFUSALS: list[tuple[str, Callable[[], Any], str]] = [
    ("mass zero", lambda: Species(mass_u=0, charge_number=1), "mass_u"),
    ("charge zero", lambda: Species(mass_u=1, charge_number=0), "charge_number"),
    ("charge 2^31", lambda: Species(mass_u=1, charge_number=2**31), "charge_number"),
    (
        "charge below",
        lambda: Species(mass_u=1, charge_number=-(2**31) - 1),
        "charge_number",
    ),
    ("n zero", lambda: dist(n_particles=0), "n_particles"),
    ("n above", lambda: dist(n_particles=1_000_001), "n_particles"),
    ("seed negative", lambda: dist(seed=-1), "seed"),
    ("seed 2^53", lambda: dist(seed=2**53), "seed"),
    ("current negative", lambda: dist(current_a=-1e-9), "current_a"),
    ("current nan", lambda: dist(current_a=math.nan), "current_a"),
    ("current per m negative", lambda: dist(current_a_per_m=-1.0), "current_a_per_m"),
    (
        "axis zero",
        lambda: Frame(origin_m=[0, 0, 0], axis=[0, 0, 0], u=[1, 0, 0]),
        "axis",
    ),
    ("u zero", lambda: Frame(origin_m=[0, 0, 0], axis=[0, 0, 1], u=[0, 0, 0]), "u"),
    (
        "u collinear",
        lambda: Frame(origin_m=[0, 0, 0], axis=[0, 0, 1], u=[0.9999999e-6, 0, 1]),
        "u",
    ),
    ("u missing", lambda: Frame(origin_m=[0, 0, 0], axis=[0, 0, 1]), ""),
    ("u with 2 numbers", lambda: Frame(origin_m=[0, 0], axis=[0, 1], u=[1, 0, 0]), "u"),
    (
        "axis length",
        lambda: Frame(origin_m=[0, 0, 0], axis=[0, 1], u=[1, 0, 0]),
        "axis",
    ),
    ("origin_m length", lambda: Frame(origin_m=[0], axis=[0, 1]), "origin_m"),
    ("origin_m inf", lambda: Frame(origin_m=[math.inf, 0], axis=[0, 1]), "origin_m[0]"),
    ("line zero", lambda: Line(half_extent_m=[0, 0, 0]).to_wire(), "half_extent_m"),
    ("line two", lambda: Line(half_extent_m=[1, 0]), "half_extent_m"),
    ("disk radius_m", lambda: Disk(radius_m=0).to_wire(), "radius_m"),
    (
        "disk inner negative",
        lambda: Disk(radius_m=1, inner_radius_m=-1),
        "inner_radius_m",
    ),
    ("disk ring", lambda: Disk(radius_m=1, inner_radius_m=1), "inner_radius_m"),
    (
        "rect u",
        lambda: Rectangle(half_width_u_m=0, half_width_v_m=1).to_wire(),
        "half_width_u_m",
    ),
    (
        "rect v",
        lambda: Rectangle(half_width_u_m=1, half_width_v_m=0).to_wire(),
        "half_width_v_m",
    ),
    ("gauss negative", lambda: GaussianPosition(std_u_m=1, std_v_m=-1), "std_v_m"),
    ("gauss zero", lambda: GaussianPosition(std_u_m=0, std_v_m=0).to_wire(), ""),
    ("slope zero", lambda: GaussianDirection(slope_std=0).to_wire(), "slope_std"),
    ("slope above 1", lambda: GaussianDirection(slope_std=1.0000001), "slope_std"),
    (
        "fwhm zero",
        lambda: GaussianDirection.from_fwhm_rad(0 * deg).to_wire(),
        "slope_std",
    ),
    (
        "cone zero",
        lambda: UniformCone(half_angle_rad=0 * deg).to_wire(),
        "half_angle_rad",
    ),
    (
        "cone above 90",
        lambda: UniformCone(half_angle_rad=90.001 * deg),
        "half_angle_rad",
    ),
    (
        "beta zero",
        lambda: TwissPlane(alpha=0, beta_m=0, emittance_rms_m_rad=1e-6),
        "beta_m",
    ),
    (
        "emittance zero",
        lambda: TwissPlane(alpha=0, beta_m=1, emittance_rms_m_rad=0),
        "emittance_rms_m_rad",
    ),
    (
        "alpha inf",
        lambda: TwissPlane(alpha=math.inf, beta_m=1, emittance_rms_m_rad=1e-6),
        "alpha",
    ),
    (
        "edge zero",
        lambda: TwissPlane.from_edge(alpha=0, beta_m=1, emittance_edge_m_rad=0),
        "emittance_edge_m_rad",
    ),
    (
        "normalised without beta gamma",
        lambda: TwissPlane.from_normalised(
            alpha=0, beta_m=1, emittance_normalised_rms_m_rad=1e-6, beta_gamma=0
        ),
        "beta_gamma",
    ),
    ("profile", lambda: Twiss(profile="flat", u=PLANE, v=PLANE), "profile"),  # type: ignore[arg-type]
    ("energy zero", lambda: FixedEnergy(value_ev=0), "value_ev"),
    ("uniform min", lambda: UniformEnergy(min_ev=0, max_ev=1), "min_ev"),
    ("uniform equal", lambda: UniformEnergy(min_ev=1, max_ev=1).to_wire(), "max_ev"),
    ("gauss centre", lambda: GaussianEnergy(center_ev=0, fwhm_ev=1), "center_ev"),
    ("gauss fwhm", lambda: GaussianEnergy(center_ev=1, fwhm_ev=0).to_wire(), "fwhm_ev"),
    ("time above", lambda: FixedTime(value_s=1000.0000000000001), "value_s"),
    ("time below", lambda: FixedTime(value_s=-1000.0000000000001), "value_s"),
    ("uniform time start", lambda: UniformTime(start_s=-1001, end_s=0), "start_s"),
    ("uniform time end", lambda: UniformTime(start_s=0, end_s=1001), "end_s"),
    ("uniform time equal", lambda: UniformTime(start_s=1, end_s=1).to_wire(), "end_s"),
    ("gauss time fwhm", lambda: GaussianTime(center_s=0, fwhm_s=0).to_wire(), "fwhm_s"),
    (
        "gauss time reach",
        lambda: GaussianTime(center_s=-600, fwhm_s=100.00000000001),
        "fwhm_s",
    ),
    ("sha short", lambda: Asset(sha256="ab", n_particles=1), "sha256"),
    ("sha upper", lambda: Asset(sha256=SHA.upper(), n_particles=1), "sha256"),
    ("particle_list zero", lambda: Asset(sha256=SHA, n_particles=0), "n_particles"),
    (
        "particle_list above",
        lambda: Asset(sha256=SHA, n_particles=1_000_001),
        "n_particles",
    ),
    ("max rows zero", lambda: listed(n=5, max_rows=0), "max_rows"),
    ("max rows above", lambda: listed(n=5, max_rows=6), "max_rows"),
    ("name empty", lambda: Group(name="", source=listed()), "name"),
    ("name 65", lambda: Group(name="x" * 65, source=listed()), "name"),
    ("name space", lambda: Group(name=" a", source=listed()), "name"),
    ("name nbsp", lambda: Group(name="a\u00a0", source=listed()), "name"),
    ("name control", lambda: Group(name="a\tb", source=listed()), "name"),
    ("name c1", lambda: Group(name="a\u0085b", source=listed()), "name"),
    ("id pattern", lambda: Group(name="a", source=listed(), id="a b"), "id"),
    ("groups zero", lambda: Beam([]).to_wire(), "groups"),
    (
        "groups 65",
        lambda: Beam(
            [Group(name=f"g{i}", source=dist(n_particles=1)) for i in range(65)]
        ),
        "groups",
    ),
    (
        "duplicate name",
        lambda: Beam(
            [Group(name="a", source=listed()), Group(name="a", source=listed())]
        ),
        "groups[1].name",
    ),
    (
        "sum above",
        lambda: Beam(
            [
                Group(name="a", source=dist(n_particles=1_000_000)),
                Group(name="b", source=listed(n=5, max_rows=1)),
            ]
        ).to_wire(),
        "groups",
    ),
    ("frequency", lambda: uniform_over_period(0), "frequency_hz"),
    ("period too late", lambda: uniform_over_period(9e-4), "end_s"),
]
PLANE = TwissPlane(alpha=0, beta_m=1, emittance_rms_m_rad=1e-6)


@pytest.mark.parametrize(
    ("build", "path"), [r[1:] for r in REFUSALS], ids=[r[0] for r in REFUSALS]
)
def test_each_range_is_refused_with_the_field_name(
    build: Callable[[], Any], path: str
) -> None:
    with pytest.raises(BeamError) as info:
        build()
    assert info.value.path == path
    assert isinstance(info.value, ValueError)


def test_accepted_ends_of_each_range() -> None:
    Species(mass_u=5e-324, charge_number=-(2**31))
    dist(seed=0)
    dist(seed=2**53 - 1)
    Frame(origin_m=[0, 0, 0], axis=[0, 0, 1], u=[1.000000000001e-6, 0, 1])
    GaussianDirection(slope_std=1)
    UniformCone(half_angle_rad=90 * deg)
    FixedTime(value_s=1000)
    GaussianTime(center_s=-600, fwhm_s=100)
    UniformTime(start_s=-1000, end_s=1000)
    listed(n=5, max_rows=5)
    Group(name="x" * 64, source=listed())


def test_a_gaussian_twiss_refuses_an_edge_emittance() -> None:
    edge = TwissPlane.from_edge(alpha=0, beta_m=1, emittance_edge_m_rad=4e-6)
    assert edge.emittance_rms_m_rad == 1e-6
    with pytest.raises(BeamError) as info:
        Twiss(profile="gaussian", u=PLANE, v=edge)
    assert info.value.path == "v"


def test_normalised_emittance_divides_by_beta_gamma() -> None:
    bg = beta_gamma(1000.0, 39.948)
    plane = TwissPlane.from_normalised(
        alpha=0, beta_m=1, emittance_normalised_rms_m_rad=1e-6, beta_gamma=bg
    )
    assert plane.emittance_rms_m_rad == pytest.approx(1e-6 / bg, rel=1e-15)
    assert plane.to_wire()["emittance_rms_m_rad"] == plane.emittance_rms_m_rad


def test_small_angle_fwhm_converts_to_sigma_slope() -> None:
    assert FWHM_PER_SIGMA == 2.3548200450309493
    direction = GaussianDirection.from_fwhm_rad(2.0 * deg)
    assert direction.slope_std == 0.014823461823991656


def test_a_two_number_frame_is_a_model_form_only() -> None:
    frame = Frame(origin_m=[0.0, -0.015], axis=[0.0, 1.0])
    group = Group(name="g", id="g1", source=dist(frame=frame))
    with pytest.raises(BeamError) as info:
        group.to_wire()
    assert info.value.path == "source.frame"
    model = group.to_model()
    assert model["source"]["frame"] == {"origin_m": [0.0, -0.015], "axis": [0.0, 1.0]}
    assert model["id"] == "g1"
    assert model["enabled"] is True


def test_a_model_group_has_no_max_rows() -> None:
    group = Group(name="g", id="g1", source=listed(max_rows=3))
    with pytest.raises(BeamError) as info:
        group.to_model()
    assert info.value.path == "source.max_rows"
    assert Group(name="g", id="g1", source=listed()).to_model()["source"] == {
        "kind": "particle_list",
        "particle_list": {"sha256": SHA, "n_particles": 5000},
    }


# Seeds ---------------------------------------------------------------------


def test_each_new_group_gets_a_different_seed() -> None:
    beam = Beam(
        [Group(name=f"g{i}", source=dist(seed=None)) for i in range(5)]
        + [Group(name="stated", source=dist(seed=9))]
    )
    seeds = [g.source.seed for g in beam.groups if isinstance(g.source, Distribution)]
    assert seeds == [10, 11, 12, 13, 14, 9]
    assert len(set(seeds)) == len(seeds)
    again = Beam([Group(name=f"g{i}", source=dist(seed=None)) for i in range(5)])
    assert [g.source.seed for g in again.groups] == [0, 1, 2, 3, 4]  # type: ignore[union-attr]


def test_a_seed_past_the_limit_takes_the_smallest_unused() -> None:
    beam = Beam(
        [
            Group(name="top", source=dist(seed=2**53 - 1)),
            Group(name="zero", source=dist(seed=0)),
            Group(name="new", source=dist(seed=None)),
        ]
    )
    assert beam.groups[2].source.seed == 1  # type: ignore[union-attr]


def test_a_group_without_a_seed_is_not_written_alone() -> None:
    with pytest.raises(BeamError) as info:
        Group(name="g", source=dist(seed=None)).to_wire()
    assert info.value.path == "source.seed"


# Run override --------------------------------------------------------------


def _model_groups() -> list[dict[str, Any]]:
    return [
        Group(name="Ar+", id="g1", source=dist(seed=42)).to_model(),
        Group(name="He+", id="g2", enabled=False, source=dist(seed=7)).to_model(),
        Group(name="file", id="g3", source=listed()).to_model(),
    ]


def test_replace_group_returns_the_whole_list() -> None:
    groups = _model_groups()
    before = copy.deepcopy(groups)
    out = replace_group(
        groups, "g2", Group(name="He+", source=dist(n_particles=7, seed=None))
    )
    assert groups == before
    assert len(out) == 3
    assert out[0] == groups[0]
    assert out[2] == groups[2]
    assert out[1]["id"] == "g2"
    assert out[1]["enabled"] is False
    assert out[1]["source"]["n_particles"] == 7
    assert out[1]["source"]["seed"] == 7
    out[0]["name"] = "changed"
    assert groups[0]["name"] == "Ar+"


def test_replace_group_takes_stated_values() -> None:
    out = replace_group(
        _model_groups(),
        "g2",
        Group(name="He2+", enabled=True, source=dist(seed=3)),
    )
    assert out[1]["name"] == "He2+"
    assert out[1]["enabled"] is True
    assert out[1]["source"]["seed"] == 3


def test_replacing_a_list_with_a_distribution_gets_a_new_seed() -> None:
    out = replace_group(
        _model_groups(), "g3", Group(name="file", source=dist(seed=None))
    )
    assert out[2]["source"]["seed"] == 43


def test_replace_group_refusals() -> None:
    with pytest.raises(BeamError) as info:
        replace_group(_model_groups(), "nope", Group(name="x", source=listed()))
    assert info.value.path == "id"
    with pytest.raises(BeamError) as info:
        replace_group(_model_groups(), "g2", Group(name="Ar+", source=listed()))
    assert info.value.path == "name"
    with pytest.raises(BeamError) as info:
        replace_group(_model_groups(), "g2", Group(name="x", id="g9", source=listed()))
    assert info.value.path == "id"


# Helpers -------------------------------------------------------------------


def test_uniform_over_period_spans_one_period() -> None:
    t = uniform_over_period(2.5e6, start_s=1e-6)
    assert t.start_s == 1e-6
    assert t.end_s == 1e-6 + 1 / 2.5e6


def test_cartesian_product_varies_the_last_axis_fastest() -> None:
    rows = cartesian_product(a=[1, 2], b=["x", "y", "z"])
    assert rows == [
        {"a": 1, "b": "x"},
        {"a": 1, "b": "y"},
        {"a": 1, "b": "z"},
        {"a": 2, "b": "x"},
        {"a": 2, "b": "y"},
        {"a": 2, "b": "z"},
    ]
    assert cartesian_product(a=[1], b=[]) == []
    with pytest.raises(ValueError):
        cartesian_product()


def test_speed_from_energy() -> None:
    c = 299_792_458.0
    # A 1 keV electron: beta = 0.0624 to three figures.
    electron = 0.000548579909065
    v = speed_from_energy(1000.0, electron)
    assert v / c == pytest.approx(0.06247, abs=1e-5)
    classical = speed_from_energy(1000.0, electron, mechanics="classical")
    assert classical > v
    # Slow ions: relativistic and classical agree to order E / (m c^2).
    ar_rel = speed_from_energy(1000.0, 39.948)
    ar_cl = speed_from_energy(1000.0, 39.948, mechanics="classical")
    assert ar_rel == pytest.approx(ar_cl, rel=1e-7)
    by_hand = math.sqrt(2 * 1000 * 1.602176634e-19 / (39.948 * 1.66053906660e-27))
    assert ar_cl == pytest.approx(by_hand, rel=1e-15)
    with pytest.raises(BeamError):
        speed_from_energy(1000.0, 1.0, mechanics="other")  # type: ignore[arg-type]


def test_ray_fan_spaces_rays_evenly_in_angle() -> None:
    fan = ray_fan(
        origin_m=[0, 0, -0.015],
        axis=[0, 0, 2],
        u=[1, 0, 0],
        half_angle_rad=10 * deg,
        n_rays=5,
        energy_ev=1000,
        mass_u=39.948,
        charge_number=1,
        current_a=1e-9,
    )
    speed = speed_from_energy(1000, 39.948)
    angles = [math.degrees(math.atan2(p.vx, p.vz)) for p in fan]
    assert angles == pytest.approx([-10, -5, 0, 5, 10], abs=1e-12)
    for p in fan:
        assert (p.x, p.y, p.z) == (0.0, 0.0, -0.015)
        assert p.vy == 0.0
        assert math.hypot(p.vx, p.vy, p.vz) == pytest.approx(speed, rel=1e-15)
        assert (p.mass_amu, p.charge_number, p.current_a, p.t) == (39.948, 1, 1e-9, 0)
    one = ray_fan(
        origin_m=[0, 0, 0],
        axis=[1, 0, 0],
        u=[0, 1, 0],
        half_angle_rad=5 * deg,
        n_rays=1,
        energy_ev=10,
        mass_u=1,
        charge_number=1,
    )
    assert len(one) == 1
    assert one[0].vy == 0.0
    assert one[0].current_a is None
