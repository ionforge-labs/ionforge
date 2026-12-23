"""The generator names each case of a union and marks tagged unions."""

from __future__ import annotations

import importlib.util
import re
import typing
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from ionforge.desktop import _generated as gen

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate_engine_types.py"


@pytest.fixture(scope="module")
def generator() -> Any:
    spec = importlib.util.spec_from_file_location("generate_engine_types", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _case(tag: str, value: str, **properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {tag: {"type": "string", "const": value}, **properties},
        "required": [tag, *properties],
    }


def test_no_generated_class_has_a_number_for_a_name() -> None:
    numbered = [name for name in gen.__all__ if re.search(r"[A-Za-z]\d+$", name)]
    assert numbered == []


def test_a_tagged_union_gets_one_definition_for_each_tag_value(
    generator: Any,
) -> None:
    union = {
        "oneOf": [
            _case("kind", "fixed", value_ev={"type": "number"}),
            _case("kind", "uniform_cone", angle={"type": "number"}),
        ]
    }
    out = generator._name_union_branches({"Law": union})
    assert list(out) == ["LawFixed", "LawUniformCone", "Law"]
    assert out["LawUniformCone"] == union["oneOf"][1]
    assert out["Law"] == {
        "oneOf": [{"$ref": "#/$defs/LawFixed"}, {"$ref": "#/$defs/LawUniformCone"}],
        "discriminator": {
            "propertyName": "kind",
            "mapping": {
                "fixed": "#/$defs/LawFixed",
                "uniform_cone": "#/$defs/LawUniformCone",
            },
        },
    }


def test_a_tag_with_other_characters_still_gives_a_class_name(generator: Any) -> None:
    union = {"oneOf": [_case("by", "solver-caps"), _case("by", "point-budget")]}
    out = generator._name_union_branches({"Limit": union})
    assert list(out) == ["LimitSolverCaps", "LimitPointBudget", "Limit"]


def test_a_union_of_one_case_is_named_and_not_discriminated(generator: Any) -> None:
    out = generator._name_union_branches({"Src": {"oneOf": [_case("kind", "stl")]}})
    assert out["Src"] == {"oneOf": [{"$ref": "#/$defs/SrcStl"}]}


def test_an_untagged_union_is_named_after_the_key_each_case_requires(
    generator: Any,
) -> None:
    cases = [
        {"type": "object", "properties": {key: {"type": "boolean"}}, "required": [key]}
        for key in ("fileTaken", "parentGone")
    ]
    out = generator._name_union_branches({"Data": {"anyOf": cases}})
    assert list(out) == ["DataFileTaken", "DataParentGone", "Data"]
    assert "discriminator" not in out["Data"]


def test_a_union_with_two_possible_tags_is_left_alone(generator: Any) -> None:
    cases = [
        _case("kind", "a", mode={"type": "string", "const": "x"}),
        _case("kind", "b", mode={"type": "string", "const": "y"}),
    ]
    schema = {"Twice": {"oneOf": cases}}
    assert generator._name_union_branches(schema) == schema


def test_a_taken_case_name_fails_loudly(generator: Any) -> None:
    defs = {"Law": {"oneOf": [_case("kind", "fixed")]}, "LawFixed": {"type": "object"}}
    with pytest.raises(ValueError, match="LawFixed"):
        generator._name_union_branches(defs)


def test_arrays_of_consecutive_fixed_lengths_become_one_range(generator: Any) -> None:
    def vector(n: int) -> dict[str, Any]:
        return {
            "type": "array",
            "items": {"type": "number"},
            "minItems": n,
            "maxItems": n,
        }

    out = generator._name_union_branches({"Vec": {"anyOf": [vector(2), vector(3)]}})
    assert out == {
        "Vec": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 2,
            "maxItems": 3,
        }
    }
    gap = {"Vec": {"anyOf": [vector(2), vector(4)]}}
    assert generator._name_union_branches(gap) == gap


def test_a_discriminator_mapping_follows_a_renamed_definition(generator: Any) -> None:
    node = {
        "oneOf": [{"$ref": "#/$defs/LawFixed"}],
        "discriminator": {
            "propertyName": "kind",
            "mapping": {"fixed": "#/$defs/LawFixed"},
        },
    }
    out = generator._rewrite(node, {"LawFixed": "LawFixedInput"})
    assert out["discriminator"]["mapping"] == {"fixed": "#/$defs/LawFixedInput"}
    assert out["oneOf"] == [{"$ref": "#/$defs/LawFixedInput"}]


@pytest.mark.parametrize(
    ("union", "tag", "cases"),
    [
        ("GroupSource", "kind", ["distribution", "particle_list"]),
        ("Transverse", "kind", ["separable", "twiss"]),
        (
            "PositionDistribution",
            "kind",
            ["point", "line", "disk", "rectangle", "gaussian"],
        ),
        ("DirectionDistribution", "kind", ["parallel", "gaussian", "uniform_cone"]),
        ("EnergyDistribution", "kind", ["fixed", "uniform", "gaussian"]),
        ("TimeDistribution", "kind", ["fixed", "uniform", "gaussian"]),
        ("ReferenceRay", "mode", ["follow_group", "fixed"]),
        ("Coil", "type", ["circular_loop", "solenoid", "helmholtz"]),
    ],
)
def test_each_union_of_the_protocol_has_a_class_for_each_case(
    union: str, tag: str, cases: list[str]
) -> None:
    members = typing.get_args(getattr(gen, union))
    assert len(members) == len(cases)
    for member, case in zip(members, cases, strict=True):
        assert issubclass(member, BaseModel)
        stem = "".join(part.capitalize() for part in case.split("_"))
        assert member.__name__ == union + stem
        assert typing.get_args(member.model_fields[tag].annotation) == (case,)


def test_a_tagged_field_is_a_discriminated_union() -> None:
    assert gen.BeamGroup.model_fields["source"].discriminator == "kind"
    assert gen.TransverseSeparable.model_fields["position"].discriminator == "kind"
    assert gen.EnsembleParams.model_fields["reference_ray"].discriminator == "mode"
