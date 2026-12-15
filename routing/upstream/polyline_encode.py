from __future__ import annotations

import numpy as np
import numpy.typing as npt


def _chunk(v: int) -> str:
    v = ~(v << 1) if v < 0 else v << 1
    out = []
    while v >= 0x20:
        out.append(chr((0x20 | (v & 0x1F)) + 63))
        v >>= 5
    out.append(chr(v + 63))
    return "".join(out)


def encode(lat: npt.NDArray[np.float64], lon: npt.NDArray[np.float64], precision: int = 5) -> str:
    f = 10**precision
    la = np.round(np.asarray(lat) * f).astype(np.int64)
    lo = np.round(np.asarray(lon) * f).astype(np.int64)
    dla = np.diff(la, prepend=0)
    dlo = np.diff(lo, prepend=0)
    return "".join(_chunk(int(a)) + _chunk(int(b)) for a, b in zip(dla, dlo, strict=True))
