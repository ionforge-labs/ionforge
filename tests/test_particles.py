"""Particle lists: the text format, its canonical form and conversions.

The files in ``data/particles`` are format examples: input files, the
canonical text each one becomes, and refused files.
"""

from __future__ import annotations

import hashlib
import math
import random
import struct
from pathlib import Path
from typing import Any

import pytest

import ionforge.particles as particles
from ionforge.particles import Particle, ParticleList, ParticleListError

DATA = Path(__file__).with_name("data") / "particles"
HEAD = (
    "# ionforge-particles 1\n"
    "# record: source\n"
    "# units: m, m/s, s, amu, e, A\n"
    "# columns: x,y,z,vx,vy,vz,t,mass_amu,charge_number,current_a\n"
)

ACCEPTED = [
    # input, species argument, canonical file, SHA-256 of the canonical text
    (
        "list-01-lf",
        None,
        "list-01",
        "c4dbd329c76a7f568b5bc36a585124769b4252c3cf44fa4bbe05000990f7d685",
    ),
    (
        "list-01-crlf",
        None,
        "list-01",
        "c4dbd329c76a7f568b5bc36a585124769b4252c3cf44fa4bbe05000990f7d685",
    ),
    (
        "list-01-no-end",
        None,
        "list-01",
        "c4dbd329c76a7f568b5bc36a585124769b4252c3cf44fa4bbe05000990f7d685",
    ),
    (
        "list-01-spaces",
        None,
        "list-01",
        "c4dbd329c76a7f568b5bc36a585124769b4252c3cf44fa4bbe05000990f7d685",
    ),
    (
        "list-02",
        None,
        "list-02",
        "1e1288c7b166cf59621fff7a35fe00a018f6d6a2a5e1967b0ed78253784bba52",
    ),
    (
        "list-03",
        {"mass_amu": 40, "charge_number": -1},
        "list-03",
        "ac83c6b205f6d65ab4c570ed699108baa48069ef9291f55c042ebb46d9346451",
    ),
]

REFUSED_FILES = [
    ("nolist-long-lf", 6, "line length"),
    ("nolist-long-crlf", 6, "line length"),
    ("nolist-bare-cr", 1, "line end"),
    ("nolist-speed", 6, "speed"),
]


def _bits(x: float) -> bytes:
    return struct.pack("<d", x)


def _row(**changes: Any) -> Particle:
    values: dict[str, Any] = {
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
        "vx": 0.0,
        "vy": 0.0,
        "vz": 1.0,
        "t": 0.0,
        "mass_amu": 40.0,
        "charge_number": 1,
        "current_a": None,
    }
    values.update(changes)
    return Particle(**values)


@pytest.mark.parametrize(("name", "species", "canonical", "sha"), ACCEPTED)
def test_each_input_becomes_its_canonical_text_and_hash(
    name: str, species: Any, canonical: str, sha: str
) -> None:
    expected = (DATA / f"{canonical}.canonical.ifp.csv").read_bytes()
    pl = ParticleList.read(DATA / f"{name}.ifp.csv", species=species)
    assert pl.to_bytes() == expected
    assert hashlib.sha256(pl.to_bytes()).hexdigest() == sha


@pytest.mark.parametrize("canonical", ["list-01", "list-02", "list-03"])
def test_canonical_text_round_trips_bit_exact(canonical: str, tmp_path: Path) -> None:
    text = (DATA / f"{canonical}.canonical.ifp.csv").read_bytes()
    pl = ParticleList.parse(text)
    assert pl.to_bytes() == text
    pl.write(tmp_path / "out.ifp.csv")
    assert (tmp_path / "out.ifp.csv").read_bytes() == text
    assert ParticleList.read(tmp_path / "out.ifp.csv") == pl


@pytest.mark.parametrize(("name", "line", "place"), REFUSED_FILES)
def test_refused_files_name_the_line(name: str, line: int, place: str) -> None:
    with pytest.raises(ParticleListError) as info:
        ParticleList.read(DATA / f"{name}.ifp.csv")
    assert (info.value.line, info.value.place) == (line, place)
    assert str(info.value).startswith(f"line {line}, {place}: ")


@pytest.mark.parametrize("end", ["\n", "\r\n", ""])
def test_a_line_of_1024_bytes_is_accepted_and_1025_refused(end: str) -> None:
    def text(n: int) -> str:
        comment = "#" + "a" * (n - 1)
        return HEAD + comment + "\n" + "1,0,0,0,0,1,0,40,1," + end

    assert len(ParticleList.parse(text(1024))) == 1
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(text(1025))
    assert (info.value.line, info.value.place) == (5, "line length")
    row = "1,0,0,0,0,1,0,40,1," + "0" * 1005
    assert len(row) == 1024
    assert len(ParticleList.parse(HEAD + row + end)) == 1
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(HEAD + row + "0" + end)
    assert (info.value.line, info.value.place) == (5, "line length")


def test_a_multibyte_line_counts_bytes() -> None:
    comment = "#" + "µ" * 512
    assert len(comment.encode()) == 1025
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(HEAD + comment + "\n1,0,0,0,0,1,0,40,1,\n")
    assert info.value.place == "line length"


def test_crlf_input_gives_the_lf_canonical_text() -> None:
    lf = (DATA / "list-01-lf.ifp.csv").read_bytes()
    crlf = (DATA / "list-01-crlf.ifp.csv").read_bytes()
    assert b"\r\n" in crlf
    assert crlf.replace(b"\r\n", b"\n") == lf
    assert ParticleList.parse(crlf).to_bytes() == ParticleList.parse(lf).to_bytes()


def test_negative_zero_reads_exactly_and_writes_as_zero() -> None:
    pl = ParticleList.parse(HEAD + "-0,0,-0.0,0,0,1,-0,40,1,-0\n")
    row = pl[0]
    assert math.copysign(1.0, row.x) == -1.0
    assert math.copysign(1.0, row.z) == -1.0
    assert row.current_a == 0.0
    assert pl.to_bytes() == (HEAD + "0e0,0e0,0e0,0e0,0e0,1e0,0e0,4e1,1,0e0\n").encode()
    positive = ParticleList([_row(current_a=0.0)])
    assert pl.to_bytes() == positive.to_bytes()


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (1e-3, "1e-3"),
        (-1.5e-2, "-1.5e-2"),
        (69455.0, "6.9455e4"),
        (5e-324, "5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e308"),
        (0.1, "1e-1"),
        (1.0, "1e0"),
        (40.0, "4e1"),
        (123456789.0, "1.23456789e8"),
        (1e21, "1e21"),
        (1e22, "1e22"),
        (2.5e-10, "2.5e-10"),
        (-2.2250738585072014e-308, "-2.2250738585072014e-308"),
        (0.30000000000000004, "3.0000000000000004e-1"),
        (0.0, "0e0"),
        (-0.0, "0e0"),
    ],
)
def test_floats_are_written_in_the_canonical_form(value: float, text: str) -> None:
    assert particles._format_float(value) == text


def test_random_values_round_trip_exactly() -> None:
    rng = random.Random(20261221)
    rows = []
    for _ in range(2000):
        bits = rng.getrandbits(64)
        x = struct.unpack("<d", struct.pack("<Q", bits))[0]
        if not math.isfinite(x):
            x = 1.0
        rows.append(
            _row(
                x=x,
                y=rng.uniform(-1, 1) * 10.0 ** rng.randint(-300, 300),
                vx=rng.uniform(-1e8, 1e8),
                t=rng.uniform(-1000, 1000),
                mass_amu=rng.uniform(1e-4, 300),
                charge_number=rng.choice([-(2**31), -3, 1, 2**31 - 1]),
                current_a=rng.choice([None, rng.uniform(0, 1e-3)]),
            )
        )
    pl = ParticleList(rows)
    text = pl.to_bytes()
    again = ParticleList.parse(text)
    for a, b in zip(rows, again, strict=True):
        for name in particles.COLUMNS:
            va, vb = getattr(a, name), getattr(b, name)
            if isinstance(va, float):
                assert _bits(va + 0.0) == _bits(vb), name
            else:
                assert va == vb, name
    assert again.to_bytes() == text
    for line in text.decode().splitlines()[4:]:
        for field in line.split(",")[:8]:
            assert "+" not in field
            mantissa, exponent = field.split("e")
            assert not exponent.lstrip("-").startswith("0") or exponent == "0"
            assert len(mantissa.lstrip("-").split(".")[0]) == 1


def test_a_refused_row_names_its_line_and_column() -> None:
    text = HEAD + "1,0,0,0,0,1,0,40,1,\n" + "1,0,0,0,0,1,1000.5,40,1,\n"
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(text)
    assert (info.value.line, info.value.place) == (6, "t")


@pytest.mark.parametrize(
    ("row", "place"),
    [
        ("nan,0,0,0,0,1,0,40,1,", "x"),
        ("inf,0,0,0,0,1,0,40,1,", "x"),
        ("1e400,0,0,0,0,1,0,40,1,", "x"),
        ("1_0,0,0,0,0,1,0,40,1,", "x"),
        ("0x1,0,0,0,0,1,0,40,1,", "x"),
        ('"1",0,0,0,0,1,0,40,1,', "x"),
        ("1,,0,0,0,1,0,40,1,", "y"),
        ("1,0,0,299792458,0,0,0,40,1,", "speed"),
        ("1,0,0,0,0,1,0,0,1,", "mass_amu"),
        ("1,0,0,0,0,1,0,40,0,", "charge_number"),
        ("1,0,0,0,0,1,0,40,1.5,", "charge_number"),
        ("1,0,0,0,0,1,0,40,2147483648,", "charge_number"),
        ("1,0,0,0,0,1,0,40,1,-5e-324", "current_a"),
        ("1,0,0,0,0,1,0,40,1", "fields"),
        ("1,0,0,0,0,1,0,40,1,,", "fields"),
    ],
)
def test_row_rules(row: str, place: str) -> None:
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(HEAD + row + "\n")
    assert (info.value.line, info.value.place) == (5, place)


@pytest.mark.parametrize(
    "row",
    [
        "+1,.5,1.,1e3,-1E-3,1,0,40,+1,",
        "1,0,0,0,0,1,0,40,1.0,",
        "1,0,0,0,0,1,0,40,1e0,",
        "1,0,0,299792457.99999994,0,0,1000,40,-2147483648,0",
    ],
)
def test_accepted_number_spellings(row: str) -> None:
    assert len(ParticleList.parse(HEAD + row + "\n")) == 1


def test_species_rules() -> None:
    no_species = (
        "# ionforge-particles 1\n# record: source\n# columns: x,y,z,vx,vy,vz\n"
        "0,0,0,0,0,1\n"
    )
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(no_species)
    assert (info.value.line, info.value.place) == (3, "species")

    class Ion:
        mass_amu = 4.0026
        charge_number = 2

    pl = ParticleList.parse(no_species, species=Ion())
    assert (pl[0].mass_amu, pl[0].charge_number) == (4.0026, 2)
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(no_species, species={"mass_amu": 0, "charge_number": 1})
    assert (info.value.line, info.value.place) == (4, "mass_amu")
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(HEAD + "1,0,0,0,0,1,0,40,1,\n", species=Ion())
    assert (info.value.line, info.value.place) == (4, "species")
    one_column = HEAD.replace(",charge_number", "") + "1,0,0,0,0,1,0,40,\n"
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(one_column)
    assert (info.value.line, info.value.place) == (4, "species")


@pytest.mark.parametrize(
    ("text", "line", "place"),
    [
        ("# ionforge-particles 2\n", 1, "header"),
        ("\ufeff" + HEAD + "1,0,0,0,0,1,0,40,1,\n", 1, "header"),
        (HEAD.replace("source", "state") + "1,0,0,0,0,1,0,40,1,\n", 2, "record"),
        (HEAD.replace("amu", "kg") + "1,0,0,0,0,1,0,40,1,\n", 3, "units"),
        (HEAD + "1,0,0,0,0,1,0,40,1,\n# units: m,m/s,s,amu,e,A\n", 6, "units"),
        (HEAD + "# record: source\n1,0,0,0,0,1,0,40,1,\n", 5, "record"),
        (HEAD.replace("vx", "speed") + "1,0,0,0,0,1,0,40,1,\n", 4, "speed"),
        (HEAD.replace("vx", "x") + "1,0,0,0,0,1,0,40,1,\n", 4, "x"),
        (HEAD, 4, "rows"),
        (
            "# ionforge-particles 1\n# columns: x,y,z,vx,vy,vz,mass_amu,charge_number\n"
            "0,0,0,0,0,1,40,1\n",
            3,
            "record",
        ),
    ],
)
def test_header_rules(text: str, line: int, place: str) -> None:
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(text)
    assert (info.value.line, info.value.place) == (line, place)


def test_a_state_table_is_named_in_the_message() -> None:
    with pytest.raises(ParticleListError, match="run state table"):
        ParticleList.parse(HEAD.replace("source", "state") + "1,0,0,0,0,1,0,40,1,\n")


def test_invalid_utf8_names_its_line() -> None:
    data = HEAD.encode() + b"1,0,0,0,0,1,0,40,1,\n# \xff\n"
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(data)
    assert (info.value.line, info.value.place) == (6, "UTF-8")


def test_comments_blank_lines_and_column_order_are_free() -> None:
    text = (
        "# ionforge-particles 1\n# a note: with a colon\n\t \n"
        "#columns:current_a , charge_number,mass_amu,t,vz,vy,vx,z,y,x\n"
        "#   record :  source\n"
        "2e-10,1,40,0,1,0,0,0,0,1\n"
        ",1,40,0,1,0,0,0,0,2\n"
    )
    pl = ParticleList.parse(text)
    assert (
        pl.to_bytes()
        == (
            HEAD + "1e0,0e0,0e0,0e0,0e0,1e0,0e0,4e1,1,2e-10\n"
            "2e0,0e0,0e0,0e0,0e0,1e0,0e0,4e1,1,\n"
        ).encode()
    )


def test_rows_are_checked_when_a_list_is_built() -> None:
    with pytest.raises(ParticleListError) as info:
        ParticleList([_row(), _row(vz=3e8)])
    assert (info.value.row, info.value.place) == (1, "speed")
    assert str(info.value).startswith("row 1, speed: ")
    with pytest.raises(ParticleListError) as info:
        ParticleList([_row(charge_number=1.0)])
    assert info.value.place == "charge_number"
    with pytest.raises(ParticleListError) as info:
        ParticleList([_row(x=True)])
    assert info.value.place == "x"
    with pytest.raises(ParticleListError) as info:
        ParticleList([])
    assert info.value.place == "rows"


def test_the_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(particles, "MAX_ROWS", 2)
    with pytest.raises(ParticleListError) as info:
        ParticleList([_row(), _row(), _row()])
    assert (info.value.row, info.value.place) == (2, "rows")
    with pytest.raises(ParticleListError) as info:
        ParticleList.parse(HEAD + "1,0,0,0,0,1,0,40,1,\n" * 3)
    assert (info.value.line, info.value.place) == (7, "rows")


def test_numpy_arrays_round_trip() -> None:
    import numpy as np

    pl = ParticleList.from_arrays(
        x=np.array([1e-3, 2e-3]),
        y=np.zeros(2),
        z=np.full(2, -0.015),
        vx=np.zeros(2),
        vy=np.zeros(2),
        vz=np.full(2, 6.9455e4),
        mass_amu=39.948,
        charge_number=np.array([1, 2]),
        current_a=np.array([2e-10, np.nan]),
    )
    assert (
        pl.to_bytes()
        == (
            HEAD + "1e-3,0e0,-1.5e-2,0e0,0e0,6.9455e4,0e0,3.9948e1,1,2e-10\n"
            "2e-3,0e0,-1.5e-2,0e0,0e0,6.9455e4,0e0,3.9948e1,2,\n"
        ).encode()
    )
    arrays = pl.to_arrays()
    assert arrays["charge_number"].dtype == np.int64
    assert arrays["x"].dtype == np.float64
    assert arrays["current_a"][0] == 2e-10
    assert np.isnan(arrays["current_a"][1])
    assert ParticleList.from_arrays(**arrays) == pl
    with pytest.raises(ParticleListError) as info:
        ParticleList.from_arrays(
            x=[np.nan],
            y=[0],
            z=[0],
            vx=[0],
            vy=[0],
            vz=[0],
            mass_amu=1,
            charge_number=1,
        )
    assert info.value.place == "x"
    with pytest.raises(ParticleListError) as info:
        ParticleList.from_arrays(
            x=[0, 1],
            y=[0],
            z=[0, 0],
            vx=[0, 0],
            vy=[0, 0],
            vz=[0, 0],
            mass_amu=1,
            charge_number=1,
        )
    assert info.value.place == "y"


def test_pandas_round_trip() -> None:
    pl = ParticleList([_row(x=1e-3, current_a=1e-9), _row(x=2e-3, t=-1e-6)])
    frame = pl.to_dataframe()
    assert list(frame.columns) == list(particles.COLUMNS)
    assert len(frame) == 2
    assert ParticleList.from_dataframe(frame) == pl
    short = frame.drop(columns=["t", "current_a"])
    assert ParticleList.from_dataframe(short)[1].t == 0.0
    with pytest.raises(ParticleListError) as info:
        ParticleList.from_dataframe(frame.drop(columns=["vx"]))
    assert info.value.place == "vx"


def test_sequence_access() -> None:
    pl = ParticleList([_row(x=1.0), _row(x=2.0)])
    assert len(pl) == 2
    assert pl[-1].x == 2.0
    assert [p.x for p in pl] == [1.0, 2.0]
    with pytest.raises(IndexError):
        pl[2]
    assert "2 rows" in repr(pl)
