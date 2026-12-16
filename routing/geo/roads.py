"""Read the roads named in a station address, and match them to OSM road refs.

The sheet writes a station's location as the roads it stands on:

    "US-79/SR-6 & FM-485"   -> where US-79 (signed together with SR-6) meets FM-485
    "US-83"                 -> somewhere along US-83 in that town
    "HIGHWAY 69 & COBBLESTONE DR"

"/" joins names of one physical road (a concurrency: US-79 and SR-6 share the
pavement); "&" and "," separate roads that cross. parse_address() returns one
RoadGroup per physical road. Exit and mile-marker tokens are dropped here; the exit
index handles those.

OSM tags the same roads as ref="US 79;TX 6", ref="FM 485", ref="CTH A",
name="South Western Avenue". osm_refs() and normalise_street() put both sides in
the same form so they can be compared.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RoadRef:
    kind: str
    number: str  # digits without leading zeros, or a county letter code ("A", "HH")


@dataclass(frozen=True, slots=True)
class RoadGroup:
    """One physical road: its route numbers and/or its street name."""

    refs: tuple[RoadRef, ...] = ()
    street: str | None = None


# Address side --------------------------------------------------------------------

_STATE_CODES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY"
)
_CLEANUPS = (
    (re.compile(r"[()]"), " "),  # "I-44 (EASTBOUND)"
    (re.compile(r"="), "-"),  # "I=90"
    (re.compile(r"\bEXT?\b\.?"), "EXIT"),  # "I-80 EX 360", "I-35 EXT 138C"
    (re.compile(r"([A-Z0-9])EXIT"), r"\1 EXIT"),  # "I-77EXIT 2"
    (re.compile(r"EXIT-"), "EXIT "),  # "US-30 EXIT-202"
    (re.compile(r"(^|[&,/]\s*)1-(\d)"), r"\1I-\2"),  # "1-40 EXIT 77": a 1 typed for an I
    (re.compile(r"\bUS-BUS\b"), "US"),  # "US-BUS 53"
)


def clean_address(address: str) -> str:
    """Undo the sheet's common typos so the exit and road parsers see one format."""
    a = address.upper()
    for pattern, repl in _CLEANUPS:
        a = pattern.sub(repl, a)
    return " ".join(a.split())


_ADDR_PREFIX = {
    "I": "I", "IH": "I", "INTERSTATE": "I",
    "US": "US", "USHWY": "US", "USH": "US", "BUSUS": "US", "BUS": "US",
    "SR": "SR", "ST": "SR", "SH": "SR", "STATE": "SR", "STATEROUTE": "SR", "STH": "SR",
    "RT": "ANY", "RTE": "ANY", "ROUTE": "ANY", "HWY": "ANY", "HIGHWAY": "ANY",
    "CR": "CR", "COUNTYROAD": "CR", "COUNTRYROAD": "CR", "CTH": "CR", "CO": "CR",
    "FM": "FM", "RM": "FM",
    "M": "SR", "K": "SR",  # Michigan M-57, Kansas K-96
    "USBUS": "US",
    **dict.fromkeys(_STATE_CODES.split(), "SR"),  # "MN-15", "IL-38 E"
}  # fmt: skip
_DROP = re.compile(r"\b(?:EXIT|MM|MILE\s*MARKER|MILE\s*POST|MILEPOST)\b\s*#?\s*[\w.]*")
# Toll roads the sheet names instead of numbering, as OSM names them.
_NAMED_ROADS = {
    "NEW JERSEY TPKE": ("NJTP", "NJ TNPK", "NJ TURNPIKE", "NEW JERSEY TURNPIKE", "NORTH NJ TNPK"),
    "FLORIDAS TPKE": ("FL TURNPIKE", "FLORIDA TURNPIKE", "FL TPKE", "FLORIDAS TURNPIKE"),
}  # fmt: skip
# A route token: prefix, separator, number (digits with an optional direction or
# business letter, or a county letter code after CR).
_ROUTE = re.compile(
    r"^\s*(?P<prefix>[A-Z][A-Z ]*?)\s*[- =#]?\s*(?P<num>\d+[A-Z]?|[A-Z]{1,2})\s*"
    r"(?:BUS(?:INESS)?|BYP(?:ASS)?|(?:NORTH|SOUTH|EAST|WEST)(?:BOUND)?|[NSEW]B?|ALT)?\s*$"
)
_BARE_NUMBER = re.compile(r"^\s*(\d+)[A-Z]?\s*$")


def parse_address(address: str, state: str | None = None) -> list[RoadGroup]:
    """state: the station's state; "CO-12" is a state route only in Colorado."""
    groups: list[RoadGroup] = []
    for crossing in re.split(r"[&,]|\bAND\b|\bAT\b", clean_address(address)):
        crossing = _DROP.sub(" ", crossing).strip()
        if not crossing:
            continue
        named = next(
            (osm for osm, aliases in _NAMED_ROADS.items() if crossing.startswith(aliases)), None
        )
        if named:
            groups.append(RoadGroup(street=named))
            continue
        refs: list[RoadRef] = []
        street = None
        kind = None
        for alias in crossing.split("/"):
            ref = _parse_ref(alias, kind, state)
            if ref is not None:
                refs.append(ref)
                kind = ref.kind  # "SR-65/23": 23 is also an SR
            elif not refs and _looks_like_street(alias):
                street = normalise_street(alias)
        if refs:
            groups.append(RoadGroup(refs=tuple(dict.fromkeys(refs))))
        elif street:
            groups.append(RoadGroup(street=street))
    return groups


def _parse_ref(text: str, inherit: str | None, state: str | None = None) -> RoadRef | None:
    text = text.strip().replace("=", "-")
    if inherit and (m := _BARE_NUMBER.match(text)):
        return RoadRef(inherit, _number(m.group(1)))
    m = _ROUTE.match(text)
    if not m:
        return None
    prefix = m.group("prefix").replace(" ", "")
    kind = _ADDR_PREFIX.get(prefix)
    if prefix == "CO":  # Colorado's state code, and "county" everywhere else
        kind = "SR" if (state or "").upper() == "CO" else "CR"
    num = m.group("num")
    if kind is None:
        return None
    if num.isalpha() and kind != "CR":  # letters are only county codes ("CR-HH")
        return None
    return RoadRef(kind, _number(num))


def _number(num: str) -> str:
    digits = re.match(r"\d+", num)
    return str(int(digits.group())) if digits else num


def _looks_like_street(text: str) -> bool:
    words = normalise_street(text).split()
    return len(words) >= 2 and words[-1] in _STREET_TYPES.values()


# OSM side ------------------------------------------------------------------------

_OSM_PREFIX = {
    "I": "I", "US": "US", "CR": "CR", "CO": "CR", "CTH": "CR", "CH": "CR", "CSAH": "CR",
    "COUNTY": "CR", "COUNTYROAD": "CR", "COUNTYHIGHWAY": "CR", "FM": "FM", "RM": "FM",
}  # fmt: skip
# Everything else with a number is a state route: "TX 6", "SR 64", "M 59", "K 96",
# "N 2", "WIS 35", "PA 35", "NJ 73", "STATE 9".
_OSM_NUMBERED = re.compile(r"^\s*([A-Za-z][A-Za-z .]*?)[\s-]*(\d+)")
# A county letter code needs a separator: "CTH HH", not the "S" of "US".
_OSM_LETTERED = re.compile(r"^\s*([A-Za-z][A-Za-z .]*?)[\s-]+([A-Z]{1,2})\s*$")


def osm_refs(ref_tag: str) -> list[RoadRef]:
    """'US 79;TX 6' -> [US 79, SR 6]. Unknown shapes are skipped."""
    out = []
    for part in ref_tag.split(";"):
        m = _OSM_NUMBERED.match(part.strip()) or _OSM_LETTERED.match(part.strip())
        if not m:
            continue
        prefix = re.sub(r"[ .]", "", m.group(1).upper())
        num = m.group(2).upper()
        kind = _OSM_PREFIX.get(prefix, "SR")
        if num.isalpha() and kind != "CR":
            continue
        out.append(RoadRef(kind, _number(num)))
    return out


def lookup_keys(want: RoadRef) -> list[str]:
    """Index keys a wanted ref can match. A bare "HWY 69" (kind ANY) means a US or
    state route numbered 69, never an interstate or county road."""
    kinds = ("US", "SR") if want.kind == "ANY" else (want.kind,)
    return [f"{k}:{want.number}" for k in kinds]


def ref_key(have: RoadRef) -> str:
    return f"{have.kind}:{have.number}"


# Street names --------------------------------------------------------------------

_STREET_TYPES = {
    "AVENUE": "AVE", "AVE": "AVE", "AV": "AVE", "STREET": "ST", "ST": "ST",
    "ROAD": "RD", "RD": "RD", "DRIVE": "DR", "DR": "DR", "BOULEVARD": "BLVD",
    "BLVD": "BLVD", "HIGHWAY": "HWY", "HWY": "HWY", "PARKWAY": "PKWY", "PKWY": "PKWY",
    "PIKE": "PIKE", "LANE": "LN", "LN": "LN", "WAY": "WAY", "TRAIL": "TRL", "TRL": "TRL",
    "COURT": "CT", "CT": "CT", "PLACE": "PL", "PL": "PL", "CIRCLE": "CIR", "CIR": "CIR",
    "EXPRESSWAY": "EXPY", "EXPY": "EXPY", "FREEWAY": "FWY", "FWY": "FWY",
    "TURNPIKE": "TPKE", "TPKE": "TPKE", "LOOP": "LOOP", "SPUR": "SPUR",
}  # fmt: skip
_DIRECTIONS = {
    "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
    "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW",
}  # fmt: skip


def normalise_street(name: str) -> str:
    """'South Western Avenue' and 'S WESTERN AVE' -> 'S WESTERN AVE'."""
    words = re.sub(r"[^A-Z0-9 ]", " ", name.upper().replace("'", "")).split()
    if len(words) > 2 and words[0].isdigit():  # "214 PLAINS HIGHWAY": drop the house number
        words = words[1:]
    words = [_DIRECTIONS.get(w, w) for w in words]
    if words:
        words[-1] = _STREET_TYPES.get(words[-1], words[-1])
    return " ".join(words)
