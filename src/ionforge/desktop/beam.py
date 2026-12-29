"""Typed builders for the beam of a run.

A beam is a list of 1 to 64 *groups*. Each group has a unique name and one
*source*: either a :class:`Distribution` that the engine samples, or a
:class:`ParticleListSource` that names a stored particle list. A distribution
states its species, particle count, random seed, optional current, source
frame, transverse law (position and direction, or Twiss parameters), energy
law and birth-time law::

    from ionforge.desktop.beam import (
        Beam, Disk, Distribution, Frame, GaussianDirection, GaussianEnergy,
        FixedTime, Group, Separable, Species,
    )

    beam = Beam([
        Group(
            name="Ar+",
            source=Distribution(
                species=Species(mass_amu=39.948, charge_number=1),
                n_particles=1000,
                frame=Frame(origin=[0, 0, -0.015], axis=[0, 0, 1], u=[1, 0, 0]),
                transverse=Separable(
                    position=Disk(radius=0.5e-3),
                    direction=GaussianDirection.from_fwhm_deg(2.0),
                ),
                energy=GaussianEnergy(centre_ev=1000.0, fwhm_ev=0.5),
                time=FixedTime(t_s=0.0),
            ),
        ),
    ])
    beam.to_wire()  # {"groups": [{"name": "Ar+", "source": {...}}]}

Units are SI: lengths in m, times in s, currents in A. Energies are in eV and
are the kinetic energy of one particle (they do not scale with the charge).
Masses are in atomic mass units, charges in elementary charges and angles in
degrees. A name ending in ``_u``, ``_v`` or ``_uvw`` is in the local source
frame (see :class:`Frame`).

Every builder checks its values when it is made and raises :class:`BeamError`,
which names the field, for any value the engine would refuse.

A law may have zero width (a ``GaussianEnergy`` with ``fwhm_ev=0``, a ``Disk``
with ``radius=0``): a model keeps the kind that was chosen, and the app runs
it as the exact kind (``FixedEnergy``, ``Point``). The wire form of a run has
one spelling for one meaning, so ``to_wire`` refuses a zero-width form and
names the exact kind to use.

Output follows one rule. A key that has a default (``revolve`` false,
``Disk.inner_radius`` 0, ``GaussianPosition.sigma_w`` 0) is always written. A
key that can be unset (``current_a``, ``current_a_per_m``, ``max_rows``) is
written only when it is set, and is never written as ``null``. ``None`` means
unset; a ``None`` for a key that cannot be unset is refused. ``seed`` has no
fixed default: a group made without one gets a seed that no other group of its
beam uses (see :class:`Beam`).
"""

from __future__ import annotations

import copy
import dataclasses
import itertools
import math
import numbers
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from ionforge.particles import MAX_ABS_TIME_S, SPEED_OF_LIGHT_M_S, ParticleList

__all__ = [
    "ATOMIC_MASS_UNIT_KG",
    "ELEMENTARY_CHARGE_C",
    "FWHM_PER_SIGMA",
    "Asset",
    "Beam",
    "BeamError",
    "Disk",
    "Distribution",
    "FixedEnergy",
    "FixedTime",
    "Frame",
    "GaussianDirection",
    "GaussianEnergy",
    "GaussianPosition",
    "GaussianTime",
    "Group",
    "GroupColour",
    "Line",
    "Parallel",
    "ParticleListSource",
    "Point",
    "Rectangle",
    "Separable",
    "Species",
    "Twiss",
    "TwissPlane",
    "UniformCone",
    "UniformEnergy",
    "UniformTime",
    "beta_gamma",
    "cartesian_product",
    "ray_fan",
    "replace_group",
    "speed_from_energy",
    "uniform_over_period",
]

FWHM_PER_SIGMA = 2.3548200450309493
"""Full width at half maximum of a normal distribution, in standard deviations.

``2 sqrt(2 ln 2)``. Every FWHM of a beam and of a result uses this one number.
"""

ATOMIC_MASS_UNIT_KG = 1.66053906660e-27
"""Atomic mass unit, kg (CODATA 2018)."""

ELEMENTARY_CHARGE_C = 1.602176634e-19
"""Elementary charge, C (exact)."""

MAX_GROUPS = 64
MAX_PARTICLES = 1_000_000
MAX_SEED = 2**53 - 1
_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1
_COLLINEAR = 1e-6
_SHA256 = re.compile(r"[0-9a-f]{64}")
_GROUP_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

GroupColour = Literal[
    "orange", "sky_blue", "green", "yellow", "blue", "vermilion", "pink"
]
"""The colours a beam group can have in the app (``Group.colour``)."""

_COLOURS: tuple[str, ...] = get_args(GroupColour)


class BeamError(ValueError):
    """A beam value that the engine would refuse.

    Attributes:
        path: Where the value is, as dotted keys below the object being built
            (``"radius"``, ``"groups[1].name"``). An empty path is the object
            itself. :meth:`Beam.from_wire` gives the full path from ``beam``.
        reason: What is wrong.
    """

    def __init__(self, path: str, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"{path}: {reason}" if path else reason)

    def under(self, prefix: str) -> BeamError:
        """The same error with ``prefix`` in front of its path."""
        if not self.path:
            return BeamError(prefix, self.reason)
        sep = "" if self.path.startswith("[") else "."
        return BeamError(f"{prefix}{sep}{self.path}", self.reason)


def _real(path: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise BeamError(path, f"must be a number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise BeamError(path, f"must be finite, got {result!r}")
    return result + 0.0


def _int(path: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise BeamError(path, f"must be an integer, got {value!r}")
    return int(value)


def _vector(path: str, value: Any, sizes: tuple[int, ...]) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise BeamError(path, f"must be a list of numbers, got {value!r}")
    items = list(value)
    if len(items) not in sizes:
        want = " or ".join(str(s) for s in sizes)
        raise BeamError(path, f"must have {want} numbers, got {len(items)}")
    return tuple(_real(f"{path}[{i}]", v) for i, v in enumerate(items))


def _set(obj: object, **values: Any) -> None:
    for name, value in values.items():
        object.__setattr__(obj, name, value)


def _expect(path: str, value: Any, types: tuple[type, ...]) -> None:
    if not isinstance(value, types):
        names = ", ".join(t.__name__ for t in types)
        raise BeamError(path, f"must be one of {names}, got {value!r}")


def _law(obj: Any, *, model: bool) -> dict[str, Any]:
    """The object of one law; the wire form refuses a zero-width form."""
    if not model:
        zero = obj._zero() if hasattr(obj, "_zero") else None
        if zero is not None:
            raise BeamError(*zero)
    return obj._out()


def _under(path: str, obj: Any, *, model: bool) -> dict[str, Any]:
    try:
        return (
            obj._dump(model=model) if hasattr(obj, "_dump") else _law(obj, model=model)
        )
    except BeamError as err:
        raise err.under(path) from None


# Position laws ------------------------------------------------------------


@dataclass(frozen=True)
class Point:
    """Every particle starts at the frame origin."""

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "point"}


@dataclass(frozen=True, kw_only=True)
class Line:
    """Uniform along a segment through the origin.

    A particle starts at ``s * half_extent_uvw`` with ``s`` uniform in
    ``[-1, 1]``.

    Args:
        half_extent_uvw: Half the segment, as ``(u, v, w)`` in the source
            frame, m.
    """

    half_extent_uvw: Sequence[float]

    def __post_init__(self) -> None:
        extent = _vector("half_extent_uvw", self.half_extent_uvw, (3,))
        _set(self, half_extent_uvw=extent)

    def _zero(self) -> tuple[str, str] | None:
        if not any(self.half_extent_uvw):
            return "half_extent_uvw", "must not be all zero; use Point"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "line", "half_extent_uvw": list(self.half_extent_uvw)}


@dataclass(frozen=True, kw_only=True)
class Disk:
    """Uniform in area over a disk or an annulus in the ``(u, v)`` plane.

    Args:
        radius: Outer radius, m. ``>= 0``.
        inner_radius: Inner radius, m. ``0 <= inner_radius < radius``, or 0
            with a radius of 0.
    """

    radius: float
    inner_radius: float = 0.0

    def __post_init__(self) -> None:
        radius = _real("radius", self.radius)
        inner = _real("inner_radius", self.inner_radius)
        if not radius >= 0:
            raise BeamError("radius", f"must be >= 0, got {radius!r}")
        if not inner >= 0:
            raise BeamError("inner_radius", f"must be >= 0, got {inner!r}")
        if not inner < radius and (radius, inner) != (0.0, 0.0):
            raise BeamError(
                "inner_radius", f"must be < radius ({radius!r}), got {inner!r}"
            )
        _set(self, radius=radius, inner_radius=inner)

    def _zero(self) -> tuple[str, str] | None:
        if self.radius == 0:
            return "radius", "must be > 0, got 0.0; use Point"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {
            "kind": "disk",
            "radius": self.radius,
            "inner_radius": self.inner_radius,
        }


@dataclass(frozen=True, kw_only=True)
class Rectangle:
    """Uniform over a rectangle in the ``(u, v)`` plane.

    Args:
        half_width_u: Half width along ``u``, m. ``>= 0``.
        half_width_v: Half width along ``v``, m. ``>= 0``.
    """

    half_width_u: float
    half_width_v: float

    def __post_init__(self) -> None:
        values = {}
        for name in ("half_width_u", "half_width_v"):
            value = _real(name, getattr(self, name))
            if not value >= 0:
                raise BeamError(name, f"must be >= 0, got {value!r}")
            values[name] = value
        _set(self, **values)

    def _zero(self) -> tuple[str, str] | None:
        for name in ("half_width_u", "half_width_v"):
            if getattr(self, name) == 0:
                return name, "must be > 0, got 0.0; use Line or Point"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {
            "kind": "rectangle",
            "half_width_u": self.half_width_u,
            "half_width_v": self.half_width_v,
        }


@dataclass(frozen=True, kw_only=True)
class GaussianPosition:
    """Independent normal offsets along ``u``, ``v`` and ``w``. Not truncated.

    Args:
        sigma_u: Standard deviation along ``u``, m. ``>= 0``.
        sigma_v: Standard deviation along ``v``, m. ``>= 0``.
        sigma_w: Standard deviation along ``w``, m. ``>= 0``.
    """

    sigma_u: float
    sigma_v: float
    sigma_w: float = 0.0

    def __post_init__(self) -> None:
        values = {}
        for name in ("sigma_u", "sigma_v", "sigma_w"):
            value = _real(name, getattr(self, name))
            if not value >= 0:
                raise BeamError(name, f"must be >= 0, got {value!r}")
            values[name] = value
        _set(self, **values)

    def _zero(self) -> tuple[str, str] | None:
        if not (self.sigma_u or self.sigma_v or self.sigma_w):
            return "", "at least one sigma must be > 0; use Point"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {
            "kind": "gaussian",
            "sigma_u": self.sigma_u,
            "sigma_v": self.sigma_v,
            "sigma_w": self.sigma_w,
        }


# Direction laws -----------------------------------------------------------


@dataclass(frozen=True)
class Parallel:
    """Every particle moves along the frame axis ``w``."""

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "parallel"}


@dataclass(frozen=True, kw_only=True)
class GaussianDirection:
    """A round normal spread of direction, exact in slopes.

    The two transverse slopes ``v_u / v_w`` and ``v_v / v_w`` are independent
    normals with standard deviation ``sigma_slope``. Every direction points
    into the forward half space.

    Args:
        sigma_slope: Standard deviation of each slope, no unit.
            ``0 <= sigma_slope <= 1``.
    """

    sigma_slope: float

    def __post_init__(self) -> None:
        value = _real("sigma_slope", self.sigma_slope)
        if not 0 <= value <= 1:
            raise BeamError("sigma_slope", f"must be in [0, 1], got {value!r}")
        _set(self, sigma_slope=value)

    def _zero(self) -> tuple[str, str] | None:
        if self.sigma_slope == 0:
            return "sigma_slope", "must be > 0, got 0.0; use Parallel"
        return None

    @classmethod
    def from_fwhm_deg(cls, fwhm_deg: float) -> GaussianDirection:
        """Build from a small-angle FWHM of the projected angle, in degrees.

        ``sigma_slope = (fwhm_deg * pi / 180) / FWHM_PER_SIGMA``. This is the
        small-angle limit: for a wide spread the FWHM of the projected angle
        is not a simple function of ``sigma_slope``.
        """
        fwhm = _real("fwhm_deg", fwhm_deg)
        return cls(sigma_slope=(fwhm * math.pi / 180.0) / FWHM_PER_SIGMA)

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "gaussian", "sigma_slope": self.sigma_slope}


@dataclass(frozen=True, kw_only=True)
class UniformCone:
    """Directions uniform in solid angle inside a cone about ``w``.

    Args:
        half_angle_deg: Half angle of the cone, degrees.
            ``0 <= half_angle_deg <= 90``.
    """

    half_angle_deg: float

    def __post_init__(self) -> None:
        value = _real("half_angle_deg", self.half_angle_deg)
        if not 0 <= value <= 90:
            raise BeamError("half_angle_deg", f"must be in [0, 90], got {value!r}")
        _set(self, half_angle_deg=value)

    def _zero(self) -> tuple[str, str] | None:
        if self.half_angle_deg == 0:
            return "half_angle_deg", "must be > 0, got 0.0; use Parallel"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "uniform_cone", "half_angle_deg": self.half_angle_deg}


Position = Point | Line | Disk | Rectangle | GaussianPosition
Direction = Parallel | GaussianDirection | UniformCone
_POSITIONS = (Point, Line, Disk, Rectangle, GaussianPosition)
_DIRECTIONS = (Parallel, GaussianDirection, UniformCone)


# Transverse laws ----------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Separable:
    """Position and direction drawn independently."""

    position: Position
    direction: Direction

    def __post_init__(self) -> None:
        _expect("position", self.position, _POSITIONS)
        _expect("direction", self.direction, _DIRECTIONS)

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width position or direction."""
        return self._dump(model=False)

    def _dump(self, *, model: bool) -> dict[str, Any]:
        return {
            "kind": "separable",
            "position": _under("position", self.position, model=model),
            "direction": _under("direction", self.direction, model=model),
        }


@dataclass(frozen=True, kw_only=True)
class TwissPlane:
    """Twiss parameters of one transverse plane.

    The emittance is always given by name, so that an RMS value and an edge
    value cannot be confused. Use the constructor for the RMS geometric
    emittance, :meth:`from_edge` for the edge emittance of a KV beam, and
    :meth:`from_normalised` for a normalised RMS emittance. No emittance in
    this module carries a factor of pi.

    With ``eps`` the RMS emittance: ``<x^2> = eps beta_m``,
    ``<x'^2> = eps (1 + alpha^2) / beta_m`` and ``<x x'> = -alpha eps``. A
    positive ``alpha`` is a converging beam.

    Args:
        alpha: Twiss alpha, no unit. Finite.
        beta_m: Twiss beta, m. Greater than 0.
        emittance_rms: RMS geometric emittance, m rad. Greater than 0.
    """

    alpha: float
    beta_m: float
    emittance_rms: float
    _basis: str = field(init=False, default="rms", repr=False, compare=False)

    def __post_init__(self) -> None:
        alpha = _real("alpha", self.alpha)
        beta = _real("beta_m", self.beta_m)
        eps = _real("emittance_rms", self.emittance_rms)
        if not beta > 0:
            raise BeamError("beta_m", f"must be > 0, got {beta!r}")
        if not eps > 0:
            raise BeamError("emittance_rms", f"must be > 0, got {eps!r}")
        _set(self, alpha=alpha, beta_m=beta, emittance_rms=eps)

    @classmethod
    def from_edge(
        cls, *, alpha: float, beta_m: float, emittance_edge: float
    ) -> TwissPlane:
        """Build from the edge emittance of a KV beam, m rad.

        The edge of a KV distribution holds every particle, and its emittance
        is exactly 4 times the RMS emittance. A Gaussian beam has no edge, so
        :class:`Twiss` refuses a plane made here with ``profile="gaussian"``.
        """
        edge = _real("emittance_edge", emittance_edge)
        if not edge > 0:
            raise BeamError("emittance_edge", f"must be > 0, got {edge!r}")
        plane = cls(alpha=alpha, beta_m=beta_m, emittance_rms=edge / 4.0)
        _set(plane, _basis="edge")
        return plane

    @classmethod
    def from_normalised(
        cls,
        *,
        alpha: float,
        beta_m: float,
        emittance_normalised_rms: float,
        beta_gamma: float,
    ) -> TwissPlane:
        """Build from a normalised RMS emittance, m rad.

        ``emittance_rms = emittance_normalised_rms / beta_gamma``, which holds
        for a paraxial beam of one energy. :func:`beta_gamma` gives the
        relativistic ``beta * gamma`` of a particle from its energy and mass.
        """
        eps_n = _real("emittance_normalised_rms", emittance_normalised_rms)
        bg = _real("beta_gamma", beta_gamma)
        if not eps_n > 0:
            raise BeamError("emittance_normalised_rms", f"must be > 0, got {eps_n!r}")
        if not bg > 0:
            raise BeamError("beta_gamma", f"must be > 0, got {bg!r}")
        return cls(alpha=alpha, beta_m=beta_m, emittance_rms=eps_n / bg)

    def to_wire(self) -> dict[str, Any]:
        """The wire object. ``emittance_m_rad`` is the RMS emittance."""
        return {
            "alpha": self.alpha,
            "beta_m": self.beta_m,
            "emittance_m_rad": self.emittance_rms,
        }


@dataclass(frozen=True, kw_only=True)
class Twiss:
    """Position and direction from Twiss parameters in two planes.

    The ``u`` and ``v`` planes are not correlated. ``profile`` is
    ``"gaussian"`` (four independent normals) or ``"kv"`` (uniform on a
    hypersphere in four dimensions, whose edge emittance is 4 times the RMS
    emittance).
    """

    profile: Literal["gaussian", "kv"]
    u: TwissPlane
    v: TwissPlane

    def __post_init__(self) -> None:
        if self.profile not in ("gaussian", "kv"):
            raise BeamError(
                "profile", f"must be 'gaussian' or 'kv', got {self.profile!r}"
            )
        for name in ("u", "v"):
            plane = getattr(self, name)
            _expect(name, plane, (TwissPlane,))
            if self.profile == "gaussian" and plane._basis == "edge":
                raise BeamError(
                    name,
                    "an edge emittance is defined for a kv profile only; "
                    "give the RMS emittance for a gaussian profile",
                )

    def to_wire(self) -> dict[str, Any]:
        """The wire object."""
        return self._dump(model=False)

    def _dump(self, *, model: bool) -> dict[str, Any]:
        return {
            "kind": "twiss",
            "profile": self.profile,
            "u": self.u.to_wire(),
            "v": self.v.to_wire(),
        }


Transverse = Separable | Twiss


# Energy and time laws -----------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class FixedEnergy:
    """Every particle has the same kinetic energy.

    Args:
        value_ev: Kinetic energy, eV. Greater than 0.
    """

    value_ev: float

    def __post_init__(self) -> None:
        value = _real("value_ev", self.value_ev)
        if not value > 0:
            raise BeamError("value_ev", f"must be > 0, got {value!r}")
        _set(self, value_ev=value)

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "fixed", "value_ev": self.value_ev}


@dataclass(frozen=True, kw_only=True)
class UniformEnergy:
    """Kinetic energy uniform in ``[min_ev, max_ev)``.

    Args:
        min_ev: Lowest energy, eV. Greater than 0.
        max_ev: Highest energy, eV. Not below ``min_ev``.
    """

    min_ev: float
    max_ev: float

    def __post_init__(self) -> None:
        low = _real("min_ev", self.min_ev)
        high = _real("max_ev", self.max_ev)
        if not low > 0:
            raise BeamError("min_ev", f"must be > 0, got {low!r}")
        if not high >= low:
            raise BeamError("max_ev", f"must be >= min_ev ({low!r}), got {high!r}")
        _set(self, min_ev=low, max_ev=high)

    def _zero(self) -> tuple[str, str] | None:
        if self.max_ev == self.min_ev:
            return "max_ev", "must be > min_ev; use FixedEnergy"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "uniform", "min_ev": self.min_ev, "max_ev": self.max_ev}


@dataclass(frozen=True, kw_only=True)
class GaussianEnergy:
    """Normal kinetic energy, truncated to positive values.

    Args:
        centre_ev: Centre of the normal before truncation, eV. Greater than 0.
        fwhm_ev: Full width at half maximum, eV. ``>= 0``.
    """

    centre_ev: float
    fwhm_ev: float

    def __post_init__(self) -> None:
        centre = _real("centre_ev", self.centre_ev)
        fwhm = _real("fwhm_ev", self.fwhm_ev)
        if not centre > 0:
            raise BeamError("centre_ev", f"must be > 0, got {centre!r}")
        if not fwhm >= 0:
            raise BeamError("fwhm_ev", f"must be >= 0, got {fwhm!r}")
        _set(self, centre_ev=centre, fwhm_ev=fwhm)

    def _zero(self) -> tuple[str, str] | None:
        if self.fwhm_ev == 0:
            return "fwhm_ev", "must be > 0, got 0.0; use FixedEnergy"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {
            "kind": "gaussian",
            "centre_ev": self.centre_ev,
            "fwhm_ev": self.fwhm_ev,
        }


def _time(path: str, value: Any) -> float:
    result = _real(path, value)
    if not abs(result) <= MAX_ABS_TIME_S:
        raise BeamError(path, f"must satisfy abs(t) <= 1000 s, got {result!r}")
    return result


@dataclass(frozen=True, kw_only=True)
class FixedTime:
    """Every particle is born at one absolute time.

    Args:
        t_s: Birth time, s. ``abs(t_s) <= 1000``.
    """

    t_s: float

    def __post_init__(self) -> None:
        _set(self, t_s=_time("t_s", self.t_s))

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "fixed", "t_s": self.t_s}


@dataclass(frozen=True, kw_only=True)
class UniformTime:
    """Birth time uniform in ``[start_s, end_s)``.

    Args:
        start_s: Earliest birth time, s. ``abs(start_s) <= 1000``.
        end_s: Latest birth time, s. ``abs(end_s) <= 1000`` and not below
            ``start_s``.
    """

    start_s: float
    end_s: float

    def __post_init__(self) -> None:
        start = _time("start_s", self.start_s)
        end = _time("end_s", self.end_s)
        if not end >= start:
            raise BeamError("end_s", f"must be >= start_s ({start!r}), got {end!r}")
        _set(self, start_s=start, end_s=end)

    def _zero(self) -> tuple[str, str] | None:
        if self.end_s == self.start_s:
            return "end_s", "must be > start_s; use FixedTime"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "uniform", "start_s": self.start_s, "end_s": self.end_s}


@dataclass(frozen=True, kw_only=True)
class GaussianTime:
    """Normal birth time. Not truncated; a negative time is valid.

    Args:
        centre_s: Centre, s.
        fwhm_s: Full width at half maximum, s. ``>= 0``, and
            ``abs(centre_s) + 4 fwhm_s <= 1000``.
    """

    centre_s: float
    fwhm_s: float

    def __post_init__(self) -> None:
        centre = _time("centre_s", self.centre_s)
        fwhm = _real("fwhm_s", self.fwhm_s)
        if not fwhm >= 0:
            raise BeamError("fwhm_s", f"must be >= 0, got {fwhm!r}")
        if not abs(centre) + 4.0 * fwhm <= MAX_ABS_TIME_S:
            raise BeamError(
                "fwhm_s",
                f"abs(centre_s) + 4 fwhm_s must be <= 1000 s, got "
                f"{abs(centre) + 4.0 * fwhm!r}",
            )
        _set(self, centre_s=centre, fwhm_s=fwhm)

    def _zero(self) -> tuple[str, str] | None:
        if self.fwhm_s == 0:
            return "fwhm_s", "must be > 0, got 0.0; use FixedTime"
        return None

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a zero-width form (see the module text)."""
        return _law(self, model=False)

    def _out(self) -> dict[str, Any]:
        return {"kind": "gaussian", "centre_s": self.centre_s, "fwhm_s": self.fwhm_s}


Energy = FixedEnergy | UniformEnergy | GaussianEnergy
Time = FixedTime | UniformTime | GaussianTime
_ENERGIES = (FixedEnergy, UniformEnergy, GaussianEnergy)
_TIMES = (FixedTime, UniformTime, GaussianTime)


def uniform_over_period(frequency_hz: float, *, start_s: float = 0.0) -> UniformTime:
    """Birth times uniform over one period of an RF drive.

    This averages over the drive phase for one drive, or for several drives
    with a common period. It does not for drives with no common period.

    Args:
        frequency_hz: Drive frequency, Hz. Greater than 0.
        start_s: Start of the period, s.
    """
    f = _real("frequency_hz", frequency_hz)
    if not f > 0:
        raise BeamError("frequency_hz", f"must be > 0, got {f!r}")
    start = _real("start_s", start_s)
    return UniformTime(start_s=start, end_s=start + 1.0 / f)


# Species and frame --------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Species:
    """The particle species of a distribution.

    Args:
        mass_amu: Mass, atomic mass units. Greater than 0.
        charge_number: Charge, elementary charges. A non-zero 32-bit integer.
    """

    mass_amu: float
    charge_number: int

    def __post_init__(self) -> None:
        mass = _real("mass_amu", self.mass_amu)
        charge = _int("charge_number", self.charge_number)
        if not mass > 0:
            raise BeamError("mass_amu", f"must be > 0, got {mass!r}")
        if not _INT32_MIN <= charge <= _INT32_MAX:
            raise BeamError("charge_number", f"must fit in 32 bits, got {charge}")
        if charge == 0:
            raise BeamError("charge_number", "must not be 0")
        _set(self, mass_amu=mass, charge_number=charge)

    def to_wire(self) -> dict[str, Any]:
        """The wire object."""
        return {"mass_amu": self.mass_amu, "charge_number": self.charge_number}


def _norm(v: Sequence[float]) -> float:
    return math.hypot(*v)


@dataclass(frozen=True, kw_only=True)
class Frame:
    """The local source frame ``(u, v, w)`` of a distribution.

    ``w`` is ``axis`` made unit length. ``u`` is the given ``u`` with its
    component along ``w`` removed, made unit length. ``v = w x u``. A local
    position ``(p_u, p_v, p_w)`` is ``origin + p_u u + p_v v + p_w w`` in the
    world. ``axis`` and ``u`` need not be unit vectors and need not be
    perpendicular; they are written as given.

    Three numbers per vector give the world frame of a run. Two numbers
    (``origin`` and ``axis`` only, no ``u``) give the model form of an
    axisymmetric ``(r, z)`` or planar ``(x, y)`` model, which the engine lifts
    to three dimensions; :meth:`Group.to_wire` refuses that form.

    Args:
        origin: Source origin, m.
        axis: Beam axis. Not zero.
        u: Reference direction for ``u``, with three numbers. Not zero and
            not within ``1e-6`` of parallel to ``axis``.
    """

    origin: Sequence[float]
    axis: Sequence[float]
    u: Sequence[float] | None = None

    def __post_init__(self) -> None:
        origin = _vector("origin", self.origin, (2, 3))
        axis = _vector("axis", self.axis, (len(origin),))
        if not _norm(axis) > 0:
            raise BeamError("axis", "must not be zero")
        u: tuple[float, ...] | None = None
        if len(origin) == 2:
            if self.u is not None:
                raise BeamError("u", "is given only with a 3-number frame")
        else:
            if self.u is None:
                raise BeamError("", "missing key 'u': a 3-number frame needs it")
            u = _vector("u", self.u, (3,))
            u_norm = _norm(u)
            if not u_norm > 0:
                raise BeamError("u", "must not be zero")
            w = _unit(axis)
            along = sum(a * b for a, b in zip(u, w, strict=True))
            perp = tuple(a - along * b for a, b in zip(u, w, strict=True))
            if _norm(perp) < _COLLINEAR * u_norm:
                raise BeamError("u", "must not be parallel to axis")
            basis = _unit(perp) + w
            if not all(math.isfinite(c) for c in basis):
                raise BeamError("", "the derived frame is not finite")
        _set(self, origin=origin, axis=axis, u=u)

    def basis(self) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
        """The unit vectors ``(u, v, w)`` in the world. Needs a 3-number frame."""
        if self.u is None:
            raise BeamError("", "a 2-number frame has no world basis")
        w = _unit(self.axis)
        along = sum(a * b for a, b in zip(self.u, w, strict=True))
        u = _unit(tuple(a - along * b for a, b in zip(self.u, w, strict=True)))
        v = (
            w[1] * u[2] - w[2] * u[1],
            w[2] * u[0] - w[0] * u[2],
            w[0] * u[1] - w[1] * u[0],
        )
        return u, v, w

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Refuses a 2-number frame."""
        if self.u is None:
            raise BeamError(
                "",
                "a 2-number frame is the model form of an axisymmetric or "
                "planar model; a run needs 3 numbers and u",
            )
        return {"origin": list(self.origin), "axis": list(self.axis), "u": list(self.u)}

    def _to_model(self) -> dict[str, Any]:
        out: dict[str, Any] = {"origin": list(self.origin), "axis": list(self.axis)}
        if self.u is not None:
            out["u"] = list(self.u)
        return out


def _unit(v: Sequence[float]) -> tuple[float, ...]:
    n = _norm(v)
    return tuple(c / n for c in v)


# Sources ------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Distribution:
    """A source that the engine samples.

    Args:
        species: The particle species.
        n_particles: Number of particles, 1 to 1,000,000.
        frame: The source frame.
        transverse: :class:`Separable` or :class:`Twiss`.
        energy: :class:`FixedEnergy`, :class:`UniformEnergy` or
            :class:`GaussianEnergy`.
        time: :class:`FixedTime`, :class:`UniformTime` or
            :class:`GaussianTime`.
        seed: Random seed, 0 to ``2**53 - 1``. Two groups with the same seed
            and the same kinds draw the same random numbers. ``None`` lets
            :class:`Beam` choose a seed that no other group uses.
        current_a: Steady current of the whole group, A. ``>= 0``; 0 makes
            the group a tracer. ``None`` states no current.
        revolve: Turn each particle by a random angle about the world z axis.
            Valid only in an axisymmetric run.
        current_a_per_m: Steady current of the whole group per metre of
            depth, A/m, for a planar model. ``>= 0``. ``None`` states no
            current.
    """

    species: Species
    n_particles: int
    frame: Frame
    transverse: Transverse
    energy: Energy
    time: Time
    seed: int | None = None
    current_a: float | None = None
    revolve: bool = False
    current_a_per_m: float | None = None

    def __post_init__(self) -> None:
        _expect("species", self.species, (Species,))
        n = _int("n_particles", self.n_particles)
        if not 1 <= n <= MAX_PARTICLES:
            raise BeamError("n_particles", f"must be 1 to 1000000, got {n}")
        _expect("frame", self.frame, (Frame,))
        _expect("transverse", self.transverse, (Separable, Twiss))
        _expect("energy", self.energy, _ENERGIES)
        _expect("time", self.time, _TIMES)
        seed = self.seed
        if seed is not None:
            seed = _int("seed", seed)
            if not 0 <= seed <= MAX_SEED:
                raise BeamError("seed", f"must be 0 to 2**53 - 1, got {seed}")
        current = self.current_a
        if current is not None:
            current = _real("current_a", current)
            if not current >= 0:
                raise BeamError("current_a", f"must be >= 0, got {current!r}")
        per_m = self.current_a_per_m
        if per_m is not None:
            per_m = _real("current_a_per_m", per_m)
            if not per_m >= 0:
                raise BeamError("current_a_per_m", f"must be >= 0, got {per_m!r}")
        if not isinstance(self.revolve, bool):
            raise BeamError("revolve", f"must be true or false, got {self.revolve!r}")
        _set(
            self,
            n_particles=n,
            seed=seed,
            current_a=current,
            current_a_per_m=per_m,
        )

    @property
    def launched(self) -> int:
        """Particles this source launches."""
        return self.n_particles

    def to_wire(self) -> dict[str, Any]:
        """The wire object. Needs a seed and a 3-number frame."""
        return self._dump(model=False)

    def _dump(self, *, model: bool) -> dict[str, Any]:
        if self.seed is None:
            raise BeamError(
                "seed", "is not set; give one, or build the group in a Beam"
            )
        out: dict[str, Any] = {
            "kind": "distribution",
            "species": self.species.to_wire(),
            "n_particles": self.n_particles,
            "seed": self.seed,
        }
        if self.current_a is not None:
            out["current_a"] = self.current_a
        if self.current_a_per_m is not None:
            out["current_a_per_m"] = self.current_a_per_m
        try:
            out["frame"] = self.frame._to_model() if model else self.frame.to_wire()
        except BeamError as err:
            raise err.under("frame") from None
        out["revolve"] = self.revolve
        out["transverse"] = _under("transverse", self.transverse, model=model)
        out["energy"] = _under("energy", self.energy, model=model)
        out["time"] = _under("time", self.time, model=model)
        return out


@dataclass(frozen=True, kw_only=True)
class Asset:
    """A reference to a stored particle list.

    Args:
        sha256: Identity of the list: 64 lower-case hex characters.
        n_particles: Row count of the whole list, 1 to 1,000,000.
    """

    sha256: str
    n_particles: int

    def __post_init__(self) -> None:
        if not isinstance(self.sha256, str) or not _SHA256.fullmatch(self.sha256):
            raise BeamError(
                "sha256", f"must be 64 lower-case hex characters, got {self.sha256!r}"
            )
        n = _int("n_particles", self.n_particles)
        if not 1 <= n <= MAX_PARTICLES:
            raise BeamError("n_particles", f"must be 1 to 1000000, got {n}")
        _set(self, n_particles=n)

    @classmethod
    def of(cls, particle_list: Any) -> Asset:
        """The reference to a list of the engine's library.

        Args:
            particle_list: An entry of ``engine.particle_lists.list()`` or
                the reply of ``engine.particle_lists.get(id)``.
        """
        return cls(sha256=particle_list.sha256, n_particles=particle_list.n_particles)

    def to_wire(self) -> dict[str, Any]:
        """The wire object."""
        return {"sha256": self.sha256, "n_particles": self.n_particles}


@dataclass(frozen=True, kw_only=True)
class ParticleListSource:
    """A source that launches the rows of a stored particle list.

    Args:
        asset: The list.
        max_rows: Launch only this many rows, spread evenly over the list:
            row ``floor(m N / max_rows)`` for ``m = 0 .. max_rows - 1``.
            1 to ``asset.n_particles``. ``None`` launches every row.
    """

    asset: Asset
    max_rows: int | None = None

    def __post_init__(self) -> None:
        _expect("asset", self.asset, (Asset,))
        if self.max_rows is not None:
            rows = _int("max_rows", self.max_rows)
            if not 1 <= rows <= self.asset.n_particles:
                raise BeamError(
                    "max_rows",
                    f"must be 1 to asset.n_particles ({self.asset.n_particles}), "
                    f"got {rows}",
                )
            _set(self, max_rows=rows)

    @property
    def launched(self) -> int:
        """Particles this source launches."""
        return self.asset.n_particles if self.max_rows is None else self.max_rows

    def to_wire(self) -> dict[str, Any]:
        """The wire object."""
        out: dict[str, Any] = {"kind": "particle_list", "asset": self.asset.to_wire()}
        if self.max_rows is not None:
            out["max_rows"] = self.max_rows
        return out


Source = Distribution | ParticleListSource


def _check_name(name: Any) -> str:
    if not isinstance(name, str):
        raise BeamError("name", f"must be a string, got {name!r}")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name):
        raise BeamError("name", "must be valid Unicode")
    if not 1 <= len(name) <= 64:
        raise BeamError("name", f"must have 1 to 64 characters, got {len(name)}")
    if name[0].isspace() or name[-1].isspace():
        raise BeamError("name", "must not start or end with white space")
    for c in name:
        o = ord(c)
        if o <= 0x1F or 0x7F <= o <= 0x9F:
            raise BeamError("name", f"must not hold control character U+{o:04X}")
    return name


@dataclass(frozen=True, kw_only=True)
class Group:
    """One beam group: a name and a source.

    Args:
        name: 1 to 64 characters, no control character, no white space at
            either end. Unique in its beam; compared exactly.
        source: :class:`Distribution` or :class:`ParticleListSource`.
        id: The group's identifier in a stored model, 1 to 64 characters of
            ``A-Z a-z 0-9 _ -``. Needed only for :meth:`to_model`.
        enabled: Whether a stored model runs the group. ``None`` keeps the
            stored value in :func:`replace_group`, and is ``True`` otherwise.
        colour: The colour of the group's rays and results in the app, one
            of :data:`GroupColour`. ``None`` keeps the stored value in
            :func:`replace_group`, and is automatic otherwise: the colour of
            the group's place in the beam. A stored model holds it; a run
            does not use it.
    """

    name: str
    source: Source
    id: str | None = None
    enabled: bool | None = None
    colour: GroupColour | None = None

    def __post_init__(self) -> None:
        _check_name(self.name)
        _expect("source", self.source, (Distribution, ParticleListSource))
        if self.id is not None and (
            not isinstance(self.id, str) or not _GROUP_ID.fullmatch(self.id)
        ):
            raise BeamError(
                "id", f"must be 1 to 64 of A-Z a-z 0-9 _ -, got {self.id!r}"
            )
        if self.enabled is not None and not isinstance(self.enabled, bool):
            raise BeamError("enabled", f"must be true or false, got {self.enabled!r}")
        if self.colour is not None and self.colour not in _COLOURS:
            choices = ", ".join(repr(c) for c in _COLOURS)
            raise BeamError(
                "colour",
                f"must be one of {choices}, or None for automatic; got {self.colour!r}",
            )

    def to_wire(self) -> dict[str, Any]:
        """The group as it goes to a run: ``{"name", "source"}``."""
        try:
            source = self.source.to_wire()
        except BeamError as err:
            raise err.under("source") from None
        return {"name": self.name, "source": source}

    def to_model(self) -> dict[str, Any]:
        """The group as a stored model holds it.

        ``{"id", "name", "enabled", "source"}``, and ``colour`` when it is
        set. A model frame may have two
        numbers per vector (see :class:`Frame`); a list source has no
        ``max_rows`` in a model, because the engine chooses it for each run.
        """
        if self.id is None:
            raise BeamError("id", "is required in a model group")
        if isinstance(self.source, ParticleListSource):
            if self.source.max_rows is not None:
                raise BeamError(
                    "source.max_rows", "is set by the engine for each run, not a model"
                )
            source = self.source.to_wire()
        else:
            try:
                source = self.source._dump(model=True)
            except BeamError as err:
                raise err.under("source") from None
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "enabled": True if self.enabled is None else self.enabled,
            "source": source,
        }
        if self.colour is not None:
            out["colour"] = self.colour
        return out


def _next_seed(used: set[int]) -> int:
    if not used:
        return 0
    candidate = max(used) + 1
    if candidate <= MAX_SEED:
        return candidate
    return next(s for s in itertools.count() if s not in used)


@dataclass(frozen=True)
class Beam:
    """The beam of a model or of a run: up to 64 groups.

    Names are unique, and so are the ids of the groups that have one.

    A group with ``enabled=False`` stays in a model and is not launched. A
    run launches at least one group and at most 1,000,000 particles over its
    groups: a distribution counts ``n_particles``, a list counts ``max_rows``
    when set, else ``asset.n_particles``. A model may hold a beam that no run
    takes (no group, or more particles); :meth:`to_wire` refuses it.

    A distribution made with ``seed=None`` gets ``1 +`` the largest seed of
    the beam so far (0 when no group has one; the smallest unused seed if that
    would pass ``2**53 - 1``), in group order. The same script therefore gives
    the same seeds every time, and no two groups share one by accident.
    :attr:`groups` holds the groups with their seeds set.
    """

    groups: tuple[Group, ...]

    def __init__(self, groups: Iterable[Group]) -> None:
        items = list(groups)
        if len(items) > MAX_GROUPS:
            raise BeamError("groups", f"must have at most 64 groups, got {len(items)}")
        names: set[str] = set()
        ids: set[str] = set()
        for i, g in enumerate(items):
            _expect(f"groups[{i}]", g, (Group,))
            if g.name in names:
                raise BeamError(f"groups[{i}].name", f"{g.name!r} is used twice")
            names.add(g.name)
            if g.id is not None and g.id in ids:
                raise BeamError(f"groups[{i}].id", f"{g.id!r} is used twice")
            ids.add(g.id or "")
        used = {
            g.source.seed
            for g in items
            if isinstance(g.source, Distribution) and g.source.seed is not None
        }
        resolved = []
        for g in items:
            if isinstance(g.source, Distribution) and g.source.seed is None:
                seed = _next_seed(used)
                used.add(seed)
                g = dataclasses.replace(
                    g, source=dataclasses.replace(g.source, seed=seed)
                )
            resolved.append(g)
        object.__setattr__(self, "groups", tuple(resolved))

    def to_wire(self) -> dict[str, Any]:
        """The ``beam`` object of a run: ``{"groups": [...]}``.

        Holds the groups that are launched (``enabled`` is not ``False``), in
        order. Refuses a beam with no such group or with more than 1,000,000
        launched particles, and a zero-width form.
        """
        launched = [g for g in self.groups if g.enabled is not False]
        if not launched:
            raise BeamError("groups", "must have 1 to 64 groups to launch, got 0")
        total = sum(g.source.launched for g in launched)
        if total > MAX_PARTICLES:
            raise BeamError(
                "groups", f"launch at most 1000000 particles in all, got {total}"
            )
        out = []
        for i, g in enumerate(launched):
            try:
                out.append(g.to_wire())
            except BeamError as err:
                raise err.under(f"groups[{i}]") from None
        return {"groups": out}

    def to_model(self) -> dict[str, Any]:
        """The ``beam`` object of a model or of a run override.

        ``{"groups": [...]}`` with each group as :meth:`Group.to_model` gives
        it, so every group needs an ``id``. This is
        the form ``engine.models.create``, ``engine.models.update`` and
        ``model.run`` take as ``params["beam"]``; they also take the
        :class:`Beam` itself.
        """
        out = []
        for i, g in enumerate(self.groups):
            try:
                out.append(g.to_model())
            except BeamError as err:
                raise err.under(f"groups[{i}]") from None
        return {"groups": out}

    @classmethod
    def from_wire(cls, data: Any) -> Beam:
        """Build a beam from its wire object, refusing what the engine refuses.

        A :class:`BeamError` has the full path from ``beam``, as in
        ``beam.groups[0].source.transverse.position.radius``.
        """
        return _read_beam(data, model=False)

    @classmethod
    def from_model(cls, data: Any) -> Beam:
        """Build a beam from the ``beam`` object of a model.

        ``data`` is ``model.params["beam"]``: groups with ``id``, ``name``,
        ``enabled``, ``colour`` and ``source``, where a frame of an
        axisymmetric or planar model has two numbers per vector. Refuses what the engine
        refuses for any model; the engine also checks the vector sizes
        against the symmetry of the model, which this method does not know.
        """
        return _read_beam(data, model=True)


# The run override ---------------------------------------------------------


def replace_group(
    groups: Sequence[Mapping[str, Any]], group_id: str, group: Group
) -> list[dict[str, Any]]:
    """Replace one group of a model and return the whole list of groups.

    A beam override of a run replaces the whole list of groups, so a change
    to one group sends every group. ``groups`` is the list a stored model
    holds (each with ``id``, ``name``, ``enabled`` and ``source``). The
    result is a new list; ``groups`` is not changed.

    The replacement keeps the replaced group's ``id``. When ``group.enabled``
    is ``None`` it keeps the replaced group's ``enabled``, and when
    ``group.colour`` is ``None`` its ``colour`` (to make the group automatic
    again, delete ``"colour"`` from the returned group). When its source is
    a distribution with ``seed=None`` it keeps the replaced group's seed, so
    the same particles are drawn; if the replaced group had no seed it gets
    ``1 +`` the largest seed of the list.

    Args:
        groups: The model's groups.
        group_id: The ``id`` of the group to replace.
        group: The new group.
    """
    out = [copy.deepcopy(dict(g)) for g in groups]
    index = next((i for i, g in enumerate(out) if g.get("id") == group_id), None)
    if index is None:
        raise BeamError("id", f"no group has id {group_id!r}")
    old = out[index]
    if group.id is not None and group.id != group_id:
        raise BeamError("id", f"the replacement has id {group.id!r}, not {group_id!r}")
    for i, g in enumerate(out):
        if i != index and g.get("name") == group.name:
            raise BeamError("name", f"{group.name!r} is used by another group")
    enabled = group.enabled
    if enabled is None:
        enabled = old.get("enabled", True)
    colour = group.colour if group.colour is not None else old.get("colour")
    source = group.source
    if isinstance(source, Distribution) and source.seed is None:
        old_source = old.get("source") or {}
        seed = (
            old_source.get("seed") if old_source.get("kind") == "distribution" else None
        )
        if seed is None:
            used = {
                g["source"]["seed"]
                for i, g in enumerate(out)
                if i != index
                and isinstance(g.get("source"), Mapping)
                and isinstance(g["source"].get("seed"), int)
            }
            seed = _next_seed(used)
        source = dataclasses.replace(source, seed=seed)
    out[index] = dataclasses.replace(
        group, id=group_id, enabled=enabled, colour=colour, source=source
    ).to_model()
    return out


# Physics helpers ----------------------------------------------------------


def _rest_energy_ev(mass_amu: float) -> float:
    return mass_amu * ATOMIC_MASS_UNIT_KG * SPEED_OF_LIGHT_M_S**2 / ELEMENTARY_CHARGE_C


def beta_gamma(energy_ev: float, mass_amu: float) -> float:
    """Relativistic ``beta * gamma`` of a particle.

    Args:
        energy_ev: Kinetic energy, eV. Greater than 0.
        mass_amu: Mass, atomic mass units. Greater than 0.
    """
    energy = _real("energy_ev", energy_ev)
    mass = _real("mass_amu", mass_amu)
    if not energy > 0:
        raise BeamError("energy_ev", f"must be > 0, got {energy!r}")
    if not mass > 0:
        raise BeamError("mass_amu", f"must be > 0, got {mass!r}")
    k = energy / _rest_energy_ev(mass)
    return math.sqrt(k * (k + 2.0))


def speed_from_energy(
    energy_ev: float,
    mass_amu: float,
    *,
    mechanics: Literal["relativistic", "classical"] = "relativistic",
) -> float:
    """Speed of a particle from its kinetic energy, m/s.

    ``"relativistic"`` gives ``c sqrt(k (k + 2)) / (1 + k)`` with ``k`` the
    kinetic energy over the rest energy. ``"classical"`` gives
    ``sqrt(2 E / m)``, which matches a run with classical mechanics and can
    exceed the speed of light.
    """
    if mechanics not in ("relativistic", "classical"):
        raise BeamError(
            "mechanics", f"must be 'relativistic' or 'classical', got {mechanics!r}"
        )
    bg = beta_gamma(energy_ev, mass_amu)
    if mechanics == "relativistic":
        return SPEED_OF_LIGHT_M_S * bg / math.sqrt(1.0 + bg * bg)
    mass_kg = float(mass_amu) * ATOMIC_MASS_UNIT_KG
    return math.sqrt(2.0 * float(energy_ev) * ELEMENTARY_CHARGE_C / mass_kg)


def ray_fan(
    *,
    origin: Sequence[float],
    axis: Sequence[float],
    u: Sequence[float],
    half_angle_deg: float,
    n_rays: int,
    energy_ev: float,
    mass_amu: float,
    charge_number: int,
    t_s: float = 0.0,
    current_a: float | None = None,
    mechanics: Literal["relativistic", "classical"] = "relativistic",
) -> ParticleList:
    """A fan of rays from one point, evenly spaced in angle, as a particle list.

    Ray ``k`` of ``n_rays`` leaves ``origin`` at the angle
    ``-half_angle_deg + 2 half_angle_deg k / (n_rays - 1)`` from ``axis``,
    turned towards ``u`` (see :class:`Frame`). One ray goes along ``axis``.
    Every ray has the same kinetic energy; :func:`speed_from_energy` gives
    its speed.

    Args:
        origin: Start point, 3 numbers, m.
        axis: Central direction, 3 numbers.
        u: Direction of positive angles, 3 numbers, not parallel to ``axis``.
        half_angle_deg: Largest angle from ``axis``, degrees. 0 to 90.
        n_rays: Number of rays, 1 to 1,000,000.
        energy_ev: Kinetic energy of each ray, eV.
        mass_amu: Mass, atomic mass units.
        charge_number: Charge, elementary charges.
        t_s: Birth time of every ray, s.
        current_a: Current of each ray, A, or ``None`` for unset.
        mechanics: How energy becomes speed.
    """
    frame = Frame(origin=_vector("origin", origin, (3,)), axis=axis, u=u)
    half = _real("half_angle_deg", half_angle_deg)
    if not 0 <= half <= 90:
        raise BeamError("half_angle_deg", f"must be 0 to 90, got {half!r}")
    n = _int("n_rays", n_rays)
    if not 1 <= n <= MAX_PARTICLES:
        raise BeamError("n_rays", f"must be 1 to 1000000, got {n}")
    speed = speed_from_energy(energy_ev, mass_amu, mechanics=mechanics)
    u_hat, _, w = frame.basis()
    rows = []
    for k in range(n):
        angle = 0.0 if n == 1 else math.radians(-half + 2.0 * half * k / (n - 1))
        c, s = math.cos(angle), math.sin(angle)
        velocity = [speed * (c * wi + s * ui) for wi, ui in zip(w, u_hat, strict=True)]
        rows.append((*frame.origin, *velocity, t_s, mass_amu, charge_number, current_a))
    return ParticleList(rows)


def cartesian_product(**axes: Iterable[Any]) -> list[dict[str, Any]]:
    """Every combination of the given values, in a stated order.

    The first keyword varies slowest and the last varies fastest::

        cartesian_product(energy_ev=[100, 200], angle_deg=[-1, 0, 1])
        # [{"energy_ev": 100, "angle_deg": -1}, {"energy_ev": 100, "angle_deg": 0},
        #  ..., {"energy_ev": 200, "angle_deg": 1}]
    """
    if not axes:
        raise ValueError("give at least one sequence of values")
    names = list(axes)
    values = [list(v) for v in axes.values()]
    return [
        dict(zip(names, combo, strict=True)) for combo in itertools.product(*values)
    ]


# Reading the wire ---------------------------------------------------------


def _obj(
    path: str, value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise BeamError(path, f"must be an object, got {type(value).__name__}")
    for key in value:
        if key not in required and key not in optional:
            raise BeamError(path, f"unknown key {key!r}")
    for key in required:
        if key not in value:
            raise BeamError(path, f"missing key {key!r}")
    for key, item in value.items():
        if item is None:
            raise BeamError(f"{path}.{key}", "must not be null")
    return dict(value)


def _build(path: str, factory: Any, **kwargs: Any) -> Any:
    try:
        return factory(**kwargs)
    except BeamError as err:
        raise err.under(path) from None


def _kinded(
    path: str, value: Any, table: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]]
) -> tuple[str, dict[str, Any]]:
    if not isinstance(value, Mapping):
        raise BeamError(path, f"must be an object, got {type(value).__name__}")
    if "kind" not in value:
        raise BeamError(path, "missing key 'kind'")
    kind = value["kind"]
    if not isinstance(kind, str) or kind not in table:
        raise BeamError(f"{path}.kind", f"unknown kind {kind!r}")
    required, optional = table[kind]
    data = _obj(path, value, ("kind", *required), optional)
    data.pop("kind")
    return kind, data


_POSITION_KINDS = {
    "point": ((), ()),
    "line": (("half_extent_uvw",), ()),
    "disk": (("radius",), ("inner_radius",)),
    "rectangle": (("half_width_u", "half_width_v"), ()),
    "gaussian": (("sigma_u", "sigma_v"), ("sigma_w",)),
}
_POSITION_TYPES: dict[str, Any] = {
    "point": Point,
    "line": Line,
    "disk": Disk,
    "rectangle": Rectangle,
    "gaussian": GaussianPosition,
}
_DIRECTION_KINDS = {
    "parallel": ((), ()),
    "gaussian": (("sigma_slope",), ()),
    "uniform_cone": (("half_angle_deg",), ()),
}
_DIRECTION_TYPES: dict[str, Any] = {
    "parallel": Parallel,
    "gaussian": GaussianDirection,
    "uniform_cone": UniformCone,
}
_ENERGY_KINDS = {
    "fixed": (("value_ev",), ()),
    "uniform": (("min_ev", "max_ev"), ()),
    "gaussian": (("centre_ev", "fwhm_ev"), ()),
}
_ENERGY_TYPES: dict[str, Any] = {
    "fixed": FixedEnergy,
    "uniform": UniformEnergy,
    "gaussian": GaussianEnergy,
}
_TIME_KINDS = {
    "fixed": (("t_s",), ()),
    "uniform": (("start_s", "end_s"), ()),
    "gaussian": (("centre_s", "fwhm_s"), ()),
}
_TIME_TYPES: dict[str, Any] = {
    "fixed": FixedTime,
    "uniform": UniformTime,
    "gaussian": GaussianTime,
}


def _read_simple(path: str, value: Any, kinds: Any, types: Any, model: bool) -> Any:
    kind, data = _kinded(path, value, kinds)
    law = _build(path, types[kind], **data)
    zero = None if model or not hasattr(law, "_zero") else law._zero()
    if zero is not None:
        raise BeamError(*zero).under(path)
    return law


def _read_plane(path: str, value: Any) -> TwissPlane:
    data = _obj(path, value, ("alpha", "beta_m", "emittance_m_rad"))
    try:
        return TwissPlane(
            alpha=data["alpha"],
            beta_m=data["beta_m"],
            emittance_rms=data["emittance_m_rad"],
        )
    except BeamError as err:
        if err.path == "emittance_rms":
            err = BeamError("emittance_m_rad", err.reason)
        raise err.under(path) from None


def _read_transverse(path: str, value: Any, model: bool) -> Transverse:
    kind, data = _kinded(
        path,
        value,
        {
            "separable": (("position", "direction"), ()),
            "twiss": (("profile", "u", "v"), ()),
        },
    )
    if kind == "separable":
        return Separable(
            position=_read_simple(
                f"{path}.position",
                data["position"],
                _POSITION_KINDS,
                _POSITION_TYPES,
                model,
            ),
            direction=_read_simple(
                f"{path}.direction",
                data["direction"],
                _DIRECTION_KINDS,
                _DIRECTION_TYPES,
                model,
            ),
        )
    if not isinstance(data["profile"], str):
        raise BeamError(f"{path}.profile", "must be 'gaussian' or 'kv'")
    return _build(
        path,
        Twiss,
        profile=data["profile"],
        u=_read_plane(f"{path}.u", data["u"]),
        v=_read_plane(f"{path}.v", data["v"]),
    )


def _read_source(path: str, value: Any, *, model: bool) -> Source:
    kind, data = _kinded(
        path,
        value,
        {
            "distribution": (
                (
                    "species",
                    "n_particles",
                    "seed",
                    "frame",
                    "transverse",
                    "energy",
                    "time",
                ),
                ("current_a", "current_a_per_m", "revolve"),
            ),
            "particle_list": (("asset",), () if model else ("max_rows",)),
        },
    )
    if kind == "particle_list":
        asset_data = _obj(f"{path}.asset", data["asset"], ("sha256", "n_particles"))
        asset = _build(f"{path}.asset", Asset, **asset_data)
        return _build(
            path, ParticleListSource, asset=asset, max_rows=data.get("max_rows")
        )
    species = _build(
        f"{path}.species",
        Species,
        **_obj(f"{path}.species", data["species"], ("mass_amu", "charge_number")),
    )
    if model:
        frame_data = _obj(f"{path}.frame", data["frame"], ("origin", "axis"), ("u",))
    else:
        frame_data = _obj(f"{path}.frame", data["frame"], ("origin", "axis", "u"))
        for key in ("origin", "axis", "u"):
            _vector(f"{path}.frame.{key}", frame_data[key], (3,))
    frame = _build(f"{path}.frame", Frame, **frame_data)
    return _build(
        path,
        Distribution,
        species=species,
        n_particles=data["n_particles"],
        seed=data["seed"],
        current_a=data.get("current_a"),
        current_a_per_m=data.get("current_a_per_m"),
        frame=frame,
        revolve=data.get("revolve", False),
        transverse=_read_transverse(f"{path}.transverse", data["transverse"], model),
        energy=_read_simple(
            f"{path}.energy", data["energy"], _ENERGY_KINDS, _ENERGY_TYPES, model
        ),
        time=_read_simple(
            f"{path}.time", data["time"], _TIME_KINDS, _TIME_TYPES, model
        ),
    )


def _read_beam(value: Any, *, model: bool) -> Beam:
    data = _obj("beam", value, ("groups",))
    groups = data["groups"]
    if not isinstance(groups, list):
        raise BeamError("beam.groups", "must be a list")
    if len(groups) > MAX_GROUPS or (not groups and not model):
        raise BeamError("beam.groups", f"must have 1 to 64 groups, got {len(groups)}")
    built = []
    for i, g in enumerate(groups):
        path = f"beam.groups[{i}]"
        if model:
            group = _obj(path, g, ("id", "name", "source"), ("enabled", "colour"))
        else:
            group = _obj(path, g, ("name", "source"))
        source = _read_source(f"{path}.source", group["source"], model=model)
        built.append(
            _build(
                path,
                Group,
                name=group["name"],
                source=source,
                id=group.get("id"),
                enabled=group.get("enabled"),
                colour=group.get("colour"),
            )
        )
    beam = _build("beam", Beam, groups=built)
    total = sum(g.source.launched for g in beam.groups)
    if not model and total > MAX_PARTICLES:
        raise BeamError(
            "beam.groups", f"launch at most 1000000 particles in all, got {total}"
        )
    return beam
