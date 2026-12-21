"""Particle lists in the ``ionforge-particles 1`` text format.

A particle list states the launch state of every particle explicitly, one row
per particle: position, velocity, birth time, species and current. It is the
way to launch particles that no built-in distribution describes, for example a
deterministic sequence of rays or the output of another program.

Units are SI throughout and are never converted:

========================  ======================================================
Column                    Meaning
========================  ======================================================
``x``, ``y``, ``z``       Position in world coordinates, m.
``vx``, ``vy``, ``vz``    Velocity in world coordinates, m/s. Speed below c.
``t``                     Absolute birth time, s. ``abs(t) <= 1000``.
``mass_amu``              Particle mass, atomic mass units. Greater than 0.
``charge_number``         Charge in elementary charges. A non-zero 32-bit
                          integer.
``current_a``             Current carried by this particle, A. ``>= 0``, or
                          unset (``None``).
========================  ======================================================

A file looks like this::

    # ionforge-particles 1
    # record: source
    # units: m, m/s, s, amu, e, A
    # columns: x,y,z,vx,vy,vz,t,mass_amu,charge_number,current_a
    1e-3,0e0,-1.5e-2,0e0,0e0,6.9455e4,0e0,3.9948e1,1,2e-10
    2e-3,0e0,-1.5e-2,0e0,0e0,6.9455e4,0e0,3.9948e1,1,

:class:`ParticleList` reads every valid spelling of the format and always
writes its canonical form: LF line ends, the four header lines above, all ten
columns in that order, each float as the shortest decimal that reads back to
the same binary64 value (``1e-3``, ``-1.5e-2``, ``6.9455e4``), every zero as
``0e0``, and an empty ``current_a`` field when the current is unset.

numpy and pandas are imported only by the methods that convert to or from
them.
"""

from __future__ import annotations

import hashlib
import io
import math
import numbers
import re
from array import array
from collections.abc import Iterable, Iterator, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    import numpy as np
    import pandas as pd

__all__ = [
    "COLUMNS",
    "MAX_LINE_BYTES",
    "MAX_ROWS",
    "Particle",
    "ParticleList",
    "ParticleListError",
]

HEADER = "# ionforge-particles 1"
"""The first line of every particle list file."""

COLUMNS: tuple[str, ...] = (
    "x",
    "y",
    "z",
    "vx",
    "vy",
    "vz",
    "t",
    "mass_amu",
    "charge_number",
    "current_a",
)
"""The columns of a particle list, in canonical order."""

UNITS = "m, m/s, s, amu, e, A"
"""The units line of a particle list. The format is SI only."""

MAX_LINE_BYTES = 1024
"""The longest line a file may hold, in bytes, without its line end."""

MAX_ROWS = 1_000_000
"""The most rows one particle list may hold."""

MAX_ABS_TIME_S = 1000.0
"""The largest absolute birth time, in seconds."""

SPEED_OF_LIGHT_M_S = 299_792_458.0
"""Speed of light in vacuum, m/s."""

_REQUIRED = ("x", "y", "z", "vx", "vy", "vz")
_FLOAT_TEXT = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DIRECTIVE = re.compile(r"[ \t]*(record|units|columns)[ \t]*:(.*)")
_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1


class ParticleListError(ValueError):
    """A particle list that the format refuses.

    Attributes:
        line: The 1-based line number in the file, or ``None`` when the list
            was not read from text.
        row: The 0-based row index, or ``None`` when the error is not about
            one row.
        place: What is wrong: a column name (``"vx"``), ``"speed"``,
            ``"species"``, ``"fields"``, ``"header"``, ``"record"``,
            ``"units"``, ``"columns"``, ``"rows"``, ``"line length"``,
            ``"line end"`` or ``"UTF-8"``.
    """

    def __init__(
        self,
        message: str,
        *,
        place: str,
        line: int | None = None,
        row: int | None = None,
    ) -> None:
        self.line = line
        self.row = row
        self.place = place
        if line is not None:
            where = f"line {line}, {place}"
        elif row is not None:
            where = f"row {row}, {place}"
        else:
            where = place
        super().__init__(f"{where}: {message}")


class Particle(NamedTuple):
    """One row of a particle list. SI units; see the module docstring."""

    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    t: float
    mass_amu: float
    charge_number: int
    current_a: float | None


def _check_row(p: Particle) -> tuple[str, str] | None:
    """Return ``(place, message)`` for the first rule the row breaks."""
    for name in COLUMNS:
        value = getattr(p, name)
        if name == "charge_number" or value is None:
            continue
        if not math.isfinite(value):
            return name, f"must be finite, got {value!r}"
    speed = math.sqrt(p.vx * p.vx + p.vy * p.vy + p.vz * p.vz)
    if not speed < SPEED_OF_LIGHT_M_S:
        return "speed", f"must be below the speed of light, got {speed!r} m/s"
    if not p.mass_amu > 0:
        return "mass_amu", f"must be > 0, got {p.mass_amu!r}"
    if not _INT32_MIN <= p.charge_number <= _INT32_MAX:
        return "charge_number", f"must fit in 32 bits, got {p.charge_number}"
    if p.charge_number == 0:
        return "charge_number", "must not be 0"
    if not abs(p.t) <= MAX_ABS_TIME_S:
        return "t", f"must satisfy abs(t) <= 1000 s, got {p.t!r}"
    if p.current_a is not None and not p.current_a >= 0:
        return "current_a", f"must be >= 0 or unset, got {p.current_a!r}"
    return None


def _as_float(value: Any, place: str, row: int) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ParticleListError(
            f"must be a number, got {value!r}", place=place, row=row
        )
    return float(value)


def _as_int(value: Any, place: str, row: int) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise ParticleListError(
            f"must be an integer, got {value!r}", place=place, row=row
        )
    return int(value)


def _format_float(value: float) -> str:
    """Write one float in the canonical form of the format.

    The digits are the shortest that read back to the same binary64 value.
    The form is ``[-]d[.ddd]e[-]n``; every zero, also ``-0.0``, is ``0e0``.
    """
    if value == 0.0:
        return "0e0"
    if not math.isfinite(value):
        raise ValueError(f"cannot write a value that is not finite: {value!r}")
    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    assert isinstance(exponent, int)
    text = "".join(str(d) for d in digits)
    power = exponent + len(text) - 1
    text = text.rstrip("0")
    mantissa = text[0] + ("." + text[1:] if len(text) > 1 else "")
    return f"{'-' if sign else ''}{mantissa}e{power}"


class _Columns:
    """Column storage: nine float columns, one integer column, a set mask."""

    def __init__(self) -> None:
        self.floats = {name: array("d") for name in COLUMNS if name != "charge_number"}
        self.charge = array("q")
        self.current_set = bytearray()

    def append(self, p: Particle) -> None:
        for name, column in self.floats.items():
            value = getattr(p, name)
            column.append(0.0 if value is None else value)
        self.charge.append(p.charge_number)
        self.current_set.append(p.current_a is not None)

    def __len__(self) -> int:
        return len(self.charge)

    def row(self, i: int) -> Particle:
        f = self.floats
        return Particle(
            f["x"][i],
            f["y"][i],
            f["z"][i],
            f["vx"][i],
            f["vy"][i],
            f["vz"][i],
            f["t"][i],
            f["mass_amu"][i],
            self.charge[i],
            f["current_a"][i] if self.current_set[i] else None,
        )


class ParticleList:
    """An immutable list of particles with explicit launch states.

    Build one from rows, from columns (``from_arrays``), from a pandas
    DataFrame (``from_dataframe``) or from file text (``read``, ``parse``).
    Every row is checked when the list is built:

    * every number is finite;
    * the speed ``sqrt(vx^2 + vy^2 + vz^2)`` is below the speed of light;
    * ``mass_amu > 0`` and ``charge_number`` is a non-zero 32-bit integer;
    * ``abs(t) <= 1000`` s;
    * ``current_a`` is unset or ``>= 0``.

    A list holds 1 to 1,000,000 rows.

    Args:
        rows: :class:`Particle` values, or sequences of ten values in the
            order of :data:`COLUMNS`.
    """

    __slots__ = ("_columns",)

    def __init__(self, rows: Iterable[Particle | Sequence[Any]]) -> None:
        columns = _Columns()
        for i, raw in enumerate(rows):
            if len(columns) >= MAX_ROWS:
                raise ParticleListError(
                    f"a list holds at most {MAX_ROWS} rows", place="rows", row=i
                )
            columns.append(_coerce_row(raw, i))
        if not len(columns):
            raise ParticleListError("a list needs at least one row", place="rows")
        self._columns = columns

    @classmethod
    def from_arrays(
        cls,
        *,
        x: Iterable[float],
        y: Iterable[float],
        z: Iterable[float],
        vx: Iterable[float],
        vy: Iterable[float],
        vz: Iterable[float],
        mass_amu: float | Iterable[float],
        charge_number: int | Iterable[int],
        t: float | Iterable[float] = 0.0,
        current_a: float | None | Iterable[float | None] = None,
    ) -> ParticleList:
        """Build a list from columns, such as numpy arrays.

        ``t``, ``mass_amu``, ``charge_number`` and ``current_a`` may be one
        value for every row. In ``current_a``, ``None`` or NaN marks a row
        whose current is unset; NaN is refused in every other column.
        """
        columns: dict[str, list[Any]] = {
            "x": list(x),
            "y": list(y),
            "z": list(z),
            "vx": list(vx),
            "vy": list(vy),
            "vz": list(vz),
        }
        n = len(columns["x"])
        for name, value in (
            ("t", t),
            ("mass_amu", mass_amu),
            ("charge_number", charge_number),
            ("current_a", current_a),
        ):
            if isinstance(value, Iterable):
                columns[name] = list(value)
            else:
                columns[name] = [value] * n
        for name, values in columns.items():
            if len(values) != n:
                raise ParticleListError(
                    f"has {len(values)} values; x has {n}", place=name
                )
        currents = [
            None if c is None or (isinstance(c, numbers.Real) and math.isnan(c)) else c
            for c in columns["current_a"]
        ]
        columns["current_a"] = currents
        return cls(zip(*(columns[name] for name in COLUMNS), strict=True))

    @classmethod
    def from_dataframe(cls, frame: pd.DataFrame) -> ParticleList:
        """Build a list from a pandas DataFrame with columns named as the format.

        ``t`` may be absent (every birth time 0) and ``current_a`` may be
        absent (every current unset). A NaN in ``current_a`` is unset.
        """
        names = list(frame.columns)
        unknown = [str(n) for n in names if n not in COLUMNS]
        if unknown:
            raise ParticleListError(f"unknown column {unknown[0]!r}", place=unknown[0])
        kwargs: dict[str, Any] = {}
        for name in COLUMNS:
            if name in names:
                kwargs[name] = frame[name].tolist()
            elif name in ("t", "current_a"):
                continue
            else:
                raise ParticleListError("column is missing", place=name)
        return cls.from_arrays(**kwargs)

    @classmethod
    def parse(
        cls,
        data: bytes | str,
        *,
        species: Mapping[str, Any] | Any | None = None,
    ) -> ParticleList:
        """Read a list from the text of a file.

        Args:
            data: The file content. ``str`` is encoded as UTF-8 first.
            species: The species of every row, for a file that has neither a
                ``mass_amu`` nor a ``charge_number`` column: a mapping or an
                object with ``mass_amu`` and ``charge_number``. Refused for a
                file that has them.

        Raises:
            ParticleListError: The text is not a valid list. ``line`` and
                ``place`` say where.
        """
        if isinstance(data, str):
            data = data.encode("utf-8")
        return _read(io.BytesIO(data), species)

    @classmethod
    def read(
        cls,
        path: str | Path,
        *,
        species: Mapping[str, Any] | Any | None = None,
    ) -> ParticleList:
        """Read a list from a file. See :meth:`parse` for ``species``.

        The file is read line by line; a line longer than 1024 bytes is
        refused before more of it is read.
        """
        with open(path, "rb") as f:
            return _read(f, species)

    def __len__(self) -> int:
        return len(self._columns)

    def __getitem__(self, index: int) -> Particle:
        n = len(self._columns)
        if not -n <= index < n:
            raise IndexError(index)
        return self._columns.row(index % n)

    def __iter__(self) -> Iterator[Particle]:
        columns = self._columns
        for i in range(len(columns)):
            yield columns.row(i)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ParticleList):
            return NotImplemented
        return self.to_bytes() == other.to_bytes()

    def __hash__(self) -> int:
        return hash(self.sha256())

    def __repr__(self) -> str:
        return f"ParticleList(<{len(self)} rows>)"

    def to_bytes(self) -> bytes:
        """The canonical text of the list, as UTF-8 bytes."""
        out = io.BytesIO()
        self._write(out)
        return out.getvalue()

    def write(self, path: str | Path) -> None:
        """Write the canonical text of the list to a file."""
        with open(path, "wb") as f:
            self._write(f)

    def sha256(self) -> str:
        """SHA-256 of :meth:`to_bytes`, as 64 lower-case hex characters."""
        return hashlib.sha256(self.to_bytes()).hexdigest()

    def to_arrays(self) -> dict[str, np.ndarray]:
        """The columns as numpy arrays, keyed by column name.

        ``charge_number`` is ``int64``; every other column is ``float64``.
        An unset ``current_a`` is NaN.
        """
        import numpy as np

        c = self._columns
        out: dict[str, np.ndarray] = {}
        for name in COLUMNS:
            if name == "charge_number":
                out[name] = np.frombuffer(c.charge, dtype=np.int64).copy()
            else:
                out[name] = np.frombuffer(c.floats[name], dtype=np.float64).copy()
        unset = np.frombuffer(bytes(c.current_set), dtype=np.uint8) == 0
        out["current_a"][unset] = np.nan
        return out

    def to_dataframe(self) -> pd.DataFrame:
        """The list as a pandas DataFrame, one row per particle.

        Requires the ``pandas`` extra. An unset ``current_a`` is NaN.
        """
        from ionforge._pandas import require_pandas

        pandas = require_pandas()
        return pandas.DataFrame(self.to_arrays(), columns=list(COLUMNS))

    def _write(self, out: IO[bytes]) -> None:
        out.write(
            (
                f"{HEADER}\n# record: source\n# units: {UNITS}\n"
                f"# columns: {','.join(COLUMNS)}\n"
            ).encode()
        )
        c = self._columns
        f = c.floats
        float_columns = [f[name] for name in COLUMNS[:8]]
        current = f["current_a"]
        lines: list[str] = []
        for i in range(len(c)):
            fields = [_format_float(col[i]) for col in float_columns]
            fields.append(str(c.charge[i]))
            fields.append(_format_float(current[i]) if c.current_set[i] else "")
            lines.append(",".join(fields))
            if len(lines) == 4096:
                out.write(("\n".join(lines) + "\n").encode())
                lines.clear()
        if lines:
            out.write(("\n".join(lines) + "\n").encode())


def _coerce_row(raw: Particle | Sequence[Any], i: int) -> Particle:
    values = list(raw)
    if len(values) != len(COLUMNS):
        raise ParticleListError(
            f"has {len(values)} values; a row has {len(COLUMNS)}",
            place="fields",
            row=i,
        )
    coerced: list[Any] = []
    for name, value in zip(COLUMNS, values, strict=True):
        if name == "charge_number":
            coerced.append(_as_int(value, name, i))
        elif name == "current_a" and value is None:
            coerced.append(None)
        else:
            coerced.append(_as_float(value, name, i))
    p = Particle(*coerced)
    problem = _check_row(p)
    if problem is not None:
        raise ParticleListError(problem[1], place=problem[0], row=i)
    return p


def _species_argument(species: Any, line: int) -> tuple[Any, Any]:
    if isinstance(species, Mapping):
        if "mass_amu" not in species or "charge_number" not in species:
            raise ParticleListError(
                "species needs mass_amu and charge_number", place="species", line=line
            )
        return species["mass_amu"], species["charge_number"]
    try:
        return species.mass_amu, species.charge_number
    except AttributeError:
        raise ParticleListError(
            "species needs mass_amu and charge_number", place="species", line=line
        ) from None


def _parse_float(text: str, place: str, line: int) -> float:
    if not _FLOAT_TEXT.fullmatch(text):
        raise ParticleListError(f"not a number: {text!r}", place=place, line=line)
    value = float(text)
    if not math.isfinite(value):
        raise ParticleListError(f"must be finite, got {text!r}", place=place, line=line)
    return value


def _parse_charge(text: str, line: int) -> int:
    if not _FLOAT_TEXT.fullmatch(text):
        raise ParticleListError(
            f"not a number: {text!r}", place="charge_number", line=line
        )
    exact = Decimal(text)
    if exact != exact.to_integral_value():
        raise ParticleListError(
            f"must be an integer, got {text!r}", place="charge_number", line=line
        )
    value = int(exact)
    if not _INT32_MIN <= value <= _INT32_MAX:
        raise ParticleListError(
            f"must fit in 32 bits, got {text!r}", place="charge_number", line=line
        )
    return value


def _read(f: IO[bytes], species: Any) -> ParticleList:
    columns = _Columns()
    line_no = 0
    seen: dict[str, int] = {}
    names: list[str] = []
    species_value: tuple[Any, Any] | None = None
    while True:
        raw = f.readline(MAX_LINE_BYTES + 3)
        if not raw:
            break
        line_no += 1
        if raw.endswith(b"\n"):
            body = raw[:-1]
            if body.endswith(b"\r"):
                body = body[:-1]
        else:
            body = raw
        if b"\r" in body:
            raise ParticleListError(
                "a line ends with LF or CRLF; found a lone CR",
                place="line end",
                line=line_no,
            )
        if len(body) > MAX_LINE_BYTES:
            raise ParticleListError(
                f"a line holds at most {MAX_LINE_BYTES} bytes",
                place="line length",
                line=line_no,
            )
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise ParticleListError(
                "the file is not valid UTF-8", place="UTF-8", line=line_no
            ) from None
        if line_no == 1:
            if text != HEADER:
                raise ParticleListError(
                    f"the first line must be {HEADER!r}", place="header", line=1
                )
            continue
        stripped = text.strip(" \t")
        if not stripped:
            continue
        if stripped.startswith("#"):
            match = _DIRECTIVE.fullmatch(stripped[1:])
            if match is None:
                continue
            name, value = match.group(1), match.group(2).strip(" \t")
            if len(columns):
                raise ParticleListError(
                    f"the {name} directive must come before the first row",
                    place=name,
                    line=line_no,
                )
            if name in seen:
                raise ParticleListError(
                    f"the {name} directive is given twice", place=name, line=line_no
                )
            seen[name] = line_no
            if name == "record":
                _check_record(value, line_no)
            elif name == "units":
                if re.sub(r"[ \t]", "", value) != UNITS.replace(" ", ""):
                    raise ParticleListError(
                        f"units must be {UNITS!r}; the format never converts units",
                        place="units",
                        line=line_no,
                    )
            else:
                names = _check_columns(value, line_no)
                has_species = "mass_amu" in names
                if has_species and species is not None:
                    raise ParticleListError(
                        "the file states its own species; give no species",
                        place="species",
                        line=line_no,
                    )
                if not has_species and species is None:
                    raise ParticleListError(
                        "the file has no species columns; give a species",
                        place="species",
                        line=line_no,
                    )
                if not has_species:
                    species_value = _species_argument(species, line_no)
            continue
        if "record" not in seen:
            raise ParticleListError(
                "the record directive must come before the first row",
                place="record",
                line=line_no,
            )
        if "columns" not in seen:
            raise ParticleListError(
                "the columns directive must come before the first row",
                place="columns",
                line=line_no,
            )
        if len(columns) >= MAX_ROWS:
            raise ParticleListError(
                f"a list holds at most {MAX_ROWS} rows", place="rows", line=line_no
            )
        columns.append(_parse_row(text, names, species_value, line_no))
    if not len(columns):
        raise ParticleListError(
            "a list needs at least one row", place="rows", line=max(line_no, 1)
        )
    result = ParticleList.__new__(ParticleList)
    result._columns = columns
    return result


def _check_record(value: str, line: int) -> None:
    if value == "source":
        return
    if value == "state":
        raise ParticleListError(
            "this is a run state table, not a source list; export a "
            "continuation list from the run instead",
            place="record",
            line=line,
        )
    raise ParticleListError(
        f"record must be 'source', got {value!r}", place="record", line=line
    )


def _check_columns(value: str, line: int) -> list[str]:
    names = [n.strip(" \t") for n in value.split(",")]
    seen: set[str] = set()
    for n in names:
        if n not in COLUMNS:
            raise ParticleListError(f"unknown column {n!r}", place=n, line=line)
        if n in seen:
            raise ParticleListError(f"column {n!r} given twice", place=n, line=line)
        seen.add(n)
    for n in _REQUIRED:
        if n not in seen:
            raise ParticleListError(f"column {n!r} is missing", place=n, line=line)
    if ("mass_amu" in seen) != ("charge_number" in seen):
        raise ParticleListError(
            "give both mass_amu and charge_number, or neither",
            place="species",
            line=line,
        )
    return names


def _parse_row(
    text: str,
    names: list[str],
    species: tuple[Any, Any] | None,
    line: int,
) -> Particle:
    fields = text.split(",")
    if len(fields) != len(names):
        raise ParticleListError(
            f"has {len(fields)} fields; the columns line names {len(names)}",
            place="fields",
            line=line,
        )
    values: dict[str, Any] = {"t": 0.0, "current_a": None}
    if species is not None:
        values["mass_amu"], values["charge_number"] = species
    for name, field in zip(names, fields, strict=True):
        field = field.strip(" \t")
        if name == "current_a" and field == "":
            continue
        if field == "":
            raise ParticleListError("the field is empty", place=name, line=line)
        if name == "charge_number":
            values[name] = _parse_charge(field, line)
        else:
            values[name] = _parse_float(field, name, line)
    for name in ("mass_amu", "charge_number"):
        value = values[name]
        bad = isinstance(value, bool) or not isinstance(
            value, numbers.Integral if name == "charge_number" else numbers.Real
        )
        if bad:
            raise ParticleListError(
                f"must be a number, got {value!r}", place=name, line=line
            )
    p = Particle(*(values[name] for name in COLUMNS))
    p = p._replace(mass_amu=float(p.mass_amu), charge_number=int(p.charge_number))
    problem = _check_row(p)
    if problem is not None:
        raise ParticleListError(problem[1], place=problem[0], line=line)
    return p
