"""GPX route parser (``.gpx``) — SkyDemon / AirNavPro export.

Prefers a ``<rte>`` (route) of ``<rtept lat lon>``; falls back to the first
``<trk>``/``<trkseg>`` of ``<trkpt>`` if the file only carries a track. Point
names come from a child ``<name>`` element when present.
"""

from __future__ import annotations

from ._xml import child_text, findall, local, parse_xml
from .model import ImportedRoute, build_route


def _points(container) -> list[tuple[str, float, float, bool]]:
    out: list[tuple[str, float, float, bool]] = []
    n = 0
    for pt in container:
        if local(pt.tag) not in ("rtept", "trkpt", "wpt"):
            continue
        try:
            lat = float(pt.attrib["lat"])
            lon = float(pt.attrib["lon"])
        except (KeyError, ValueError):
            continue
        n += 1
        name = child_text(pt, "name") or f"WPT{n}"
        out.append((name, lat, lon, False))
    return out


def parse_gpx(text: str) -> ImportedRoute:
    root = parse_xml(text)

    ordered: list[tuple[str, float, float, bool]] = []
    routes = findall(root, "rte")
    if routes:
        ordered = _points(routes[0])
    else:
        segs = findall(root, "trkseg")
        if segs:
            ordered = _points(segs[0])
        else:  # bare waypoint list
            ordered = _points(root)

    if len(ordered) < 2:
        raise ValueError("GPX has fewer than two usable route points.")

    name = None
    rte = routes[0] if routes else None
    if rte is not None:
        name = child_text(rte, "name")

    return build_route("GPX (SkyDemon / AirNavPro)", ordered, name=name)
