"""Unit tests of the unit constants."""

from __future__ import annotations

import math

import pytest

import ionforge.desktop as desktop
from ionforge.desktop import units


def test_the_values_of_the_constants() -> None:
    assert units.mm == 1e-3
    assert units.um == 1e-6
    assert units.mrad == 1e-3
    assert units.deg == math.pi / 180


def test_the_constants_make_si_values() -> None:
    assert 180 * units.deg == math.pi
    assert 5 * units.mm == 0.005


@pytest.mark.parametrize("name", ["mm", "um", "deg", "mrad"])
def test_the_package_exports_the_same_objects(name: str) -> None:
    assert name in desktop.__all__
    assert getattr(desktop, name) is getattr(units, name)


def test_units_all_lists_exactly_the_four_constants() -> None:
    assert sorted(units.__all__) == ["deg", "mm", "mrad", "um"]
