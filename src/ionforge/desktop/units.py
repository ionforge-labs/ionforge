"""Unit constants: multiply by one to write a value in SI.

The engine takes SI values and radians, and so does this SDK. These
constants make a literal readable: ``5 * mm`` is 0.005 (metres) and
``2 * deg`` is 0.0349... (radians). Divide to read a value in the unit:
``summary.spot_fwhm_gaussian_m / mm``.
"""

from math import pi
from typing import Final

__all__ = ["deg", "mm", "mrad", "um"]

mm: Final = 1e-3
"""One millimetre, in metres."""
um: Final = 1e-6
"""One micrometre, in metres."""
deg: Final = pi / 180
"""One degree, in radians."""
mrad: Final = 1e-3
"""One milliradian, in radians."""
