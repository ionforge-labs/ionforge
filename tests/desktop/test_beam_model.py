"""The model form of a beam: what the builders send to the engine.

``data/model_cases.json`` holds beams of stored models. Each case states the
symmetry of its model, whether the engine accepts the beam and, for a
refusal, the group and the place below the group that the engine names.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, get_args

import pytest

from ionforge.desktop import _generated as gen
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
    GroupColor,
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
    replace_group,
)

from .schema_check import errors, load_protocol

DATA = Path(__file__).with_name("data")
CASES = json.loads((DATA / "model_cases.json").read_text(encoding="utf-8"))
ACCEPTED = [c for c in CASES if c["engine"] == "accept"]
REFUSED = [c for c in CASES if c["engine"] == "refuse"]
UPDATE_INPUT = load_protocol()["procedures"]["models.update"]["input"]
SHA = "ab" * 32


def _protocol_errors(beam: dict[str, Any]) -> list[str]:
    """Check a beam against the input schema of ``models.update``."""
    return errors({"id": "m", "params": {"beam": beam}}, UPDATE_INPUT)


def _with_defaults(beam: dict[str, Any]) -> dict[str, Any]:
    """The beam with every key written that the builders always write."""
    out = copy.deepcopy(beam)
    for group in out["groups"]:
        group.setdefault("enabled", True)
        source = group["source"]
        if source["kind"] != "distribution":
            continue
        source.setdefault("revolve", False)
        position = source["transverse"].get("position", {})
        if position.get("kind") == "disk":
            position.setdefault("inner_radius_m", 0)
        if position.get("kind") == "gaussian":
            position.setdefault("std_w_m", 0)
    return out


def test_the_cases_cover_accepted_and_refused_beams() -> None:
    assert len(ACCEPTED) >= 40 and len(REFUSED) >= 60


@pytest.mark.parametrize("case", ACCEPTED, ids=lambda c: str(CASES.index(c)))
def test_an_accepted_model_beam_reads_and_writes_back_equal(case: Any) -> None:
    beam = Beam.from_model(case["beam"])
    out = beam.to_model()
    assert out == _with_defaults(case["beam"])
    assert _protocol_errors(out) == []
    gen.BeamGroups.model_validate(out)


@pytest.mark.parametrize("case", REFUSED, ids=lambda c: str(CASES.index(c)))
def test_a_refused_model_beam_is_refused_at_the_same_place(case: Any) -> None:
    if case.get("needs_symmetry"):
        # The engine refuses these for the symmetry of the model, which a
        # beam alone does not state.
        return
    with pytest.raises(BeamError) as info:
        Beam.from_model(case["beam"])
    if "group" in case:
        assert info.value.path == f"beam.groups[{case['group']}].{case['at']}"
    else:
        assert info.value.path == case["at"]


@pytest.mark.parametrize(
    "case",
    [c for c in ACCEPTED if c.get("run") == "refuse"],
    ids=lambda c: str(CASES.index(c)),
)
def test_a_model_beam_that_no_run_takes_is_refused_as_a_run_beam(case: Any) -> None:
    beam = Beam.from_model(case["beam"])
    with pytest.raises(BeamError) as info:
        beam.to_wire()
    assert info.value.path == "groups"


def test_the_fwhm_constant() -> None:
    assert FWHM_PER_SIGMA == 2.3548200450309493


def _distribution(**changes: Any) -> Distribution:
    values: dict[str, Any] = {
        "species": Species(mass_u=39.948, charge_number=1),
        "n_particles": 10,
        "frame": Frame(origin_m=[0.0, -0.015], axis=[0.0, 1.0]),
        "transverse": Separable(position=Point(), direction=Parallel()),
        "energy": FixedEnergy(value_ev=1000.0),
        "time": FixedTime(value_s=0.0),
    }
    return Distribution(**(values | changes))


def test_a_current_per_metre_round_trips_through_the_model_form() -> None:
    group = Group(
        id="g", name="sheet", source=_distribution(seed=1, current_a_per_m=2e-3)
    )
    model = {"groups": [group.to_model()]}
    assert model["groups"][0]["source"]["current_a_per_m"] == 2e-3
    assert _protocol_errors(model) == []
    back = Beam.from_model(model).groups[0].source
    assert isinstance(back, Distribution)
    assert back.current_a_per_m == 2e-3
    unset = Group(id="g", name="g", source=_distribution(seed=1)).to_model()
    assert "current_a_per_m" not in unset["source"]


def test_every_kind_in_model_form_fits_the_protocol() -> None:
    plane = TwissPlane(alpha=0.5, beta_m=1.0, emittance_rms_m_rad=1e-6)
    positions = [
        Point(),
        Line(half_extent_m=[1e-3, 0, 0]),
        Disk(radius_m=1e-3, inner_radius_m=5e-4),
        Rectangle(half_width_u_m=1e-3, half_width_v_m=2e-3),
        GaussianPosition(std_u_m=1e-3, std_v_m=1e-3, std_w_m=1e-4),
    ]
    directions = [
        Parallel(),
        GaussianDirection.from_fwhm_rad(2.0 * deg),
        UniformCone(half_angle_rad=5 * deg),
    ]
    transverses: list[Any] = [
        Separable(position=p, direction=d) for p in positions for d in directions
    ]
    transverses += [
        Twiss(profile="gaussian", u=plane, v=plane),
        Twiss(
            profile="kv",
            u=TwissPlane.from_edge(alpha=0, beta_m=1, emittance_edge_m_rad=4e-6),
            v=plane,
        ),
    ]
    energies = [
        FixedEnergy(value_ev=1000),
        UniformEnergy(min_ev=900, max_ev=1100),
        GaussianEnergy(center_ev=1000, fwhm_ev=0.5),
    ]
    times = [
        FixedTime(value_s=0),
        UniformTime(start_s=0, end_s=1e-6),
        GaussianTime(center_s=0, fwhm_s=1e-9),
    ]
    frames = [
        Frame(origin_m=[0.0, -0.015], axis=[0.0, 1.0]),
        Frame(origin_m=[0, 0, -0.015], axis=[0, 0, 1], u=[1, 0, 0]),
    ]
    groups = [
        Group(
            id=f"g{i}",
            name=f"group {i}",
            enabled=i != 3,
            source=_distribution(
                transverse=t,
                energy=energies[i % 3],
                time=times[i % 3],
                frame=frames[i % 2],
                current_a=None if i % 2 else 1e-9,
                revolve=i == 0,
            ),
        )
        for i, t in enumerate(transverses)
    ]
    groups.append(
        Group(
            id="list",
            name="list",
            source=ParticleListSource(particle_list=Asset(sha256=SHA, n_particles=5)),
        )
    )
    model = Beam(groups).to_model()
    assert _protocol_errors(model) == []
    parsed = gen.BeamGroups.model_validate(model)
    assert {type(g.source).__name__ for g in parsed.groups} == {
        "GroupSourceDistribution",
        "GroupSourceParticleList",
    }
    assert Beam.from_model(model).to_model() == model


ZERO_WIDTH: list[tuple[Any, str]] = [
    (Line(half_extent_m=[0, 0, 0]), "half_extent_m"),
    (Disk(radius_m=0), "radius_m"),
    (Rectangle(half_width_u_m=0, half_width_v_m=1e-3), "half_width_u_m"),
    (Rectangle(half_width_u_m=1e-3, half_width_v_m=0), "half_width_v_m"),
    (GaussianPosition(std_u_m=0, std_v_m=0), ""),
    (GaussianDirection(slope_std=0), "slope_std"),
    (UniformCone(half_angle_rad=0 * deg), "half_angle_rad"),
    (UniformEnergy(min_ev=5, max_ev=5), "max_ev"),
    (GaussianEnergy(center_ev=5, fwhm_ev=0), "fwhm_ev"),
    (UniformTime(start_s=1, end_s=1), "end_s"),
    (GaussianTime(center_s=0, fwhm_s=0), "fwhm_s"),
]


@pytest.mark.parametrize(("law", "place"), ZERO_WIDTH, ids=lambda v: repr(v)[:40])
def test_a_zero_width_form_goes_to_a_model_and_not_to_the_wire(
    law: Any, place: str
) -> None:
    if isinstance(law, (Line, Disk, Rectangle, GaussianPosition)):
        slot, changes = (
            "transverse.position",
            {"transverse": Separable(position=law, direction=Parallel())},
        )
    elif isinstance(law, (GaussianDirection, UniformCone)):
        slot, changes = (
            "transverse.direction",
            {"transverse": Separable(position=Point(), direction=law)},
        )
    elif isinstance(law, (UniformEnergy, GaussianEnergy)):
        slot, changes = "energy", {"energy": law}
    else:
        slot, changes = "time", {"time": law}
    group = Group(id="g", name="g", source=_distribution(seed=1, **changes))
    assert _protocol_errors({"groups": [group.to_model()]}) == []
    with pytest.raises(BeamError) as info:
        law.to_wire()
    assert info.value.path == place
    world = Frame(origin_m=[0, 0, 0], axis=[0, 0, 1], u=[1, 0, 0])
    on_wire = Group(name="g", source=_distribution(seed=1, frame=world, **changes))
    with pytest.raises(BeamError) as nested:
        Beam([on_wire]).to_wire()
    want = f"groups[0].source.{slot}" + (f".{place}" if place else "")
    assert nested.value.path == want


def test_a_ring_of_zero_width_and_a_zero_emittance_are_refused() -> None:
    with pytest.raises(BeamError, match="inner_radius_m"):
        Disk(radius_m=1e-3, inner_radius_m=1e-3)
    with pytest.raises(BeamError, match="emittance_rms_m_rad"):
        TwissPlane(alpha=0, beta_m=1, emittance_rms_m_rad=0)


def test_a_model_group_needs_an_id_and_ids_differ() -> None:
    source = _distribution()
    with pytest.raises(BeamError) as info:
        Beam([Group(name="a", source=source)]).to_model()
    assert info.value.path == "groups[0].id"
    with pytest.raises(BeamError) as twice:
        Beam(
            [
                Group(id="g", name="a", source=source),
                Group(id="g", name="b", source=source),
            ]
        )
    assert twice.value.path == "groups[1].id"


def test_a_model_may_hold_no_group_and_a_run_needs_one() -> None:
    empty = Beam([])
    assert empty.to_model() == {"groups": []}
    assert Beam.from_model({"groups": []}).groups == ()
    with pytest.raises(BeamError, match="groups"):
        empty.to_wire()
    with pytest.raises(BeamError, match="groups"):
        Beam.from_wire({"groups": []})


def test_a_disabled_group_is_not_launched() -> None:
    frame = Frame(origin_m=[0, 0, 0], axis=[0, 0, 1], u=[1, 0, 0])
    big = _distribution(n_particles=600_000, frame=frame)
    beam = Beam(
        [
            Group(id="a", name="a", source=big),
            Group(id="b", name="b", source=big, enabled=False),
        ]
    )
    assert [g["enabled"] for g in beam.to_model()["groups"]] == [True, False]
    assert [g["name"] for g in beam.to_wire()["groups"]] == ["a"]
    both = Beam(
        [Group(id="a", name="a", source=big), Group(id="b", name="b", source=big)]
    )
    assert len(both.to_model()["groups"]) == 2
    with pytest.raises(BeamError, match="1000000"):
        both.to_wire()


def test_a_model_list_group_has_no_row_limit() -> None:
    particle_list = Asset(sha256=SHA, n_particles=5)
    with pytest.raises(BeamError) as info:
        Group(
            id="l",
            name="l",
            source=ParticleListSource(particle_list=particle_list, max_rows=2),
        ).to_model()
    assert info.value.path == "source.max_rows"
    refused = {
        "groups": [
            {
                "id": "l",
                "name": "l",
                "source": {
                    "kind": "particle_list",
                    "particle_list": particle_list.to_wire(),
                    "max_rows": 2,
                },
            }
        ]
    }
    with pytest.raises(BeamError) as read:
        Beam.from_model(refused)
    assert read.value.path == "beam.groups[0].source"
    assert _protocol_errors(refused) != []


def test_an_asset_is_made_from_a_library_entry() -> None:
    entry = gen.ParticleListsGetOutput.model_validate(
        {
            "id": "lst-1",
            "name": "Ray fan",
            "sha256": SHA,
            "n_particles": 11,
            "size_bytes": 900,
            "created_at": "2026-01-01T00:00:00Z",
            "origin": "ray-fan.ifp.csv",
        }
    )
    assert Asset.of(entry) == Asset(sha256=SHA, n_particles=11)


def test_replace_group_works_on_the_groups_of_a_model() -> None:
    accepted = next(c for c in ACCEPTED if len(c["beam"]["groups"]) > 1)
    groups = accepted["beam"]["groups"]
    target = groups[1]["id"]
    new = Group(name="replacement", source=_distribution(n_particles=7))
    out = replace_group(groups, target, new)
    assert [g["id"] for g in out] == [g["id"] for g in groups]
    assert out[0] == groups[0]
    assert out[1]["name"] == "replacement"
    assert out[1]["source"]["n_particles"] == 7
    assert _protocol_errors({"groups": out}) == []


def test_group_colours_are_the_protocol_colours() -> None:
    defs = UPDATE_INPUT["$defs"]
    assert defs["BeamGroup"]["properties"]["color"] == {"$ref": "#/$defs/GroupColour"}
    assert "color" not in defs["BeamGroup"]["required"]
    assert list(get_args(GroupColor)) == defs["GroupColour"]["enum"]


@pytest.mark.parametrize("color", get_args(GroupColor))
def test_a_group_colour_round_trips_through_the_model_form(color: str) -> None:
    group = Group(name="Ar+", id="g1", color=color, source=_distribution())
    beam = Beam([group])
    out = beam.to_model()
    assert out["groups"][0]["color"] == color
    assert _protocol_errors(out) == []
    assert gen.BeamGroups.model_validate(out).groups[0].color == color
    assert Beam.from_model(out).groups[0].color == color
    assert Beam.from_model(out).to_model() == out


def test_an_automatic_colour_is_not_written() -> None:
    out = Beam([Group(name="Ar+", id="g1", source=_distribution())]).to_model()
    assert "color" not in out["groups"][0]
    assert Beam.from_model(out).groups[0].color is None


FRAME_3D = Frame(origin_m=[0.0, 0.0, -0.015], axis=[0.0, 0.0, 1.0], u=[1.0, 0.0, 0.0])


def test_a_run_wire_group_has_no_colour() -> None:
    group = Group(name="Ar+", color="pink", source=_distribution(frame=FRAME_3D))
    beam = Beam([group])
    assert beam.groups[0].to_wire().keys() == {"name", "source"}
    wire = beam.to_wire()
    wire["groups"][0]["color"] = "pink"
    with pytest.raises(BeamError) as info:
        Beam.from_wire(wire)
    assert info.value.path == "beam.groups[0]"
    assert info.value.reason == "unknown key 'color'"


def test_an_unknown_colour_is_refused_with_the_choices() -> None:
    with pytest.raises(BeamError) as info:
        Group(name="Ar+", color="red", source=_distribution())  # type: ignore[arg-type]  # wrong on purpose
    assert info.value.path == "color"
    assert str(info.value) == (
        "color: must be one of 'orange', 'sky_blue', 'green', 'yellow', "
        "'blue', 'vermilion', 'pink', or None for automatic; got 'red'"
    )


@pytest.mark.parametrize(
    ("color", "reason"),
    [
        (None, "must not be null"),
        ("Orange", "must be one of"),
        (3, "must be one of"),
    ],
)
def test_a_stored_colour_the_engine_refuses_is_refused(color: Any, reason: str) -> None:
    out = Beam([Group(name="Ar+", id="g1", source=_distribution())]).to_model()
    out["groups"][0]["color"] = color
    assert _protocol_errors(out) != []
    with pytest.raises(BeamError) as info:
        Beam.from_model(out)
    assert info.value.path == "beam.groups[0].color"
    assert info.value.reason.startswith(reason)


def test_replace_group_keeps_or_sets_the_colour() -> None:
    old = Group(name="Ar+", id="g1", color="green", source=_distribution())
    groups = Beam([old]).to_model()["groups"]
    kept = replace_group(groups, "g1", Group(name="Ar+", source=_distribution()))
    assert kept[0]["color"] == "green"
    new = Group(name="Ar+", color="vermilion", source=_distribution())
    assert replace_group(groups, "g1", new)[0]["color"] == "vermilion"
    plain = Beam([Group(name="Ar+", id="g1", source=_distribution())]).to_model()
    out = replace_group(
        plain["groups"], "g1", Group(name="Ar+", source=_distribution())
    )
    assert "color" not in out[0]
