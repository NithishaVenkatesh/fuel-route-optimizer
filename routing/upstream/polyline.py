"""Decoder for Google's encoded polyline format (what ORS returns with /json)."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt


def decode(
    encoded: str, precision: int = 5
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Return (lat, lon) arrays."""
    values: list[int] = []
    shift = result = 0
    for ch in encoded:
        b = ord(ch) - 63
        if b < 0 or b > 63:
            raise ValueError("invalid polyline character")
        result |= (b & 0x1F) << shift
        shift += 5
        if b < 0x20:
            values.append(~(result >> 1) if result & 1 else result >> 1)
            shift = result = 0
    if shift != 0 or len(values) % 2:
        raise ValueError("truncated polyline")
    arr = np.cumsum(np.asarray(values, dtype=np.int64).reshape(-1, 2), axis=0) / 10**precision
    return arr[:, 0].astype(np.float64), arr[:, 1].astype(np.float64)
