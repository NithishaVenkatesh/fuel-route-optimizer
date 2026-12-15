"""Place-name normalisation shared by the build scripts and the runtime lookup."""

from __future__ import annotations

import re

_PREFIXES = (
    (re.compile(r"^SAINTE\b"), "STE"),
    (re.compile(r"^SAINT\b"), "ST"),
    (re.compile(r"^FORT\b"), "FT"),
    (re.compile(r"^MOUNT\b"), "MT"),
    (re.compile(r"^MC\s+"), "MC"),
)
_CENSUS_SUFFIX = re.compile(
    r"\s+(CITY AND BOROUGH|CITY|TOWN|VILLAGE|CDP|BOROUGH|MUNICIPALITY|URBAN COUNTY"
    r"|CONSOLIDATED GOVERNMENT.*|METROPOLITAN GOVERNMENT.*|UNIFIED GOVERNMENT.*)$"
)


def normalise_place(name: str) -> str:
    """'Saint Johns' and 'St. Johns' -> 'ST JOHNS'; 'Mc Calla' -> 'MCCALLA'."""
    s = name.upper().replace(".", "").replace("'", "").replace("-", " ")
    s = " ".join(s.split())
    for pattern, repl in _PREFIXES:
        s = pattern.sub(repl, s)
    # Some sheets write "Sault Sainte Marie", others "Sault Ste Marie".
    s = re.sub(r"\bSAINTE\b", "STE", s)
    s = re.sub(r"\bSAINT\b", "ST", s)
    return s


def strip_census_suffix(name: str) -> str:
    """Census gazetteer names carry the legal type: 'Abbeville city' -> 'ABBEVILLE'."""
    return _CENSUS_SUFFIX.sub("", name.upper()).strip()


def compact(key: str) -> str:
    """Space-insensitive key: 'DE FOREST' == 'DEFOREST'."""
    return key.replace(" ", "")
