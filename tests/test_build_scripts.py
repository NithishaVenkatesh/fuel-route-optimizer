"""The offline data builders, run on tiny hand-made inputs."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path

import shapefile
import shapely

from scripts import build_boundary, build_places

CENSUS_HEADER = "USPS\tGEOID\tNAME\tINTPTLAT\tINTPTLONG\n"


def _geonames_row(name: str, lat: float, lon: float, admin: str, pop: int, kind: str = "P") -> str:
    f = [""] * 19
    f[1], f[2], f[4], f[5], f[6], f[10], f[14] = (
        name,
        name,
        str(lat),
        str(lon),
        kind,
        admin,
        str(pop),
    )
    return "\t".join(f) + "\n"


def _read_gz(path: Path) -> list[dict[str, str]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_build_places(tmp_path: Path) -> None:
    (tmp_path / "places.txt").write_text(
        CENSUS_HEADER
        # Census point in the bay; GeoNames has the downtown 5 mi away.
        + "TX\t1\tCorpus Christi city\t27.70\t-97.30\n"
        # No GeoNames point within 30 mi: keep the Census point.
        + "OH\t2\tGeneva city\t41.80\t-80.95\n"
    )
    (tmp_path / "zcta.txt").write_text("GEOID\tINTPTLAT\tINTPTLONG \n60601\t41.886\t-87.6227\n")
    (tmp_path / "us.txt").write_text(
        _geonames_row("Corpus Christi", 27.80, -97.40, "TX", 300000)
        + _geonames_row("Corpus Christi", 30.0, -95.0, "TX", 999999)  # a far homonym
        + _geonames_row("Geneva", 43.0, -80.0, "OH", 50)  # > 30 mi from the Census point
        + _geonames_row("Tinyville", 35.0, -90.0, "AR", 12)  # not in the Census
        + _geonames_row("Bear Lake", 35.1, -90.1, "AR", 0, kind="H")  # not a populated place
    )
    (tmp_path / "ca.txt").write_text(
        _geonames_row("Greater Sudbury", 46.49, -80.99, "08", 160000)
        + _geonames_row("Nowhere", 50.0, -100.0, "99", 1)  # unknown province code
    )
    build_places.main(
        *(str(tmp_path / f) for f in ("places.txt", "zcta.txt", "us.txt", "ca.txt")),
        out_dir=tmp_path,
    )

    rows = {(r["name"], r["state"]): r for r in _read_gz(tmp_path / "places.csv.gz")}
    assert rows[("CORPUS CHRISTI", "TX")]["source"] == "census+geonames"
    assert (rows[("CORPUS CHRISTI", "TX")]["lat"], rows[("CORPUS CHRISTI", "TX")]["lon"]) == (
        "27.80000",
        "-97.40000",
    )
    assert rows[("GENEVA", "OH")]["source"] == "census"
    assert rows[("TINYVILLE", "AR")]["source"] == "geonames"
    assert ("SUDBURY", "ON") in rows and ("GREATER SUDBURY", "ON") in rows
    assert ("BEAR LAKE", "AR") not in rows
    assert not any(state == "" or name == "NOWHERE" for name, state in rows)
    assert _read_gz(tmp_path / "zcta.csv.gz") == [
        {"zip": "60601", "lat": "41.88600", "lon": "-87.62270"}
    ]


def test_build_boundary(tmp_path: Path) -> None:
    shp = tmp_path / "nation"
    with shapefile.Writer(str(shp), shapeType=shapefile.POLYGON) as w:
        w.field("NAME", "C")
        w.poly([[(-100, 30), (-100, 40), (-90, 40), (-90, 30), (-100, 30)]])
        w.record("US")
    out = tmp_path / "us_boundary.wkb"
    build_boundary.main(str(shp) + ".shp", out=out)

    geom = shapely.from_wkb(out.read_bytes())
    assert geom.is_valid
    assert shapely.contains_xy(geom, -95, 35)
    assert shapely.contains_xy(geom, -90.001, 35)  # inside the ~200 m buffer
    assert not shapely.contains_xy(geom, -89.9, 35)
