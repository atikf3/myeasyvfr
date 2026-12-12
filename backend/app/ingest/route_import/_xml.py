"""Tiny namespace-agnostic XML helpers shared by the route parsers.

EFB exports use default namespaces (Garmin FlightPlan, GPX/TopoGrafix) and
sometimes a contradictory encoding declaration. We strip the prolog and match
elements by local name so the parsers don't carry namespace URIs around.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_PROLOG = re.compile(r"^\s*<\?xml.*?\?>", re.DOTALL)


def parse_xml(text: str) -> ET.Element:
    """Parse XML text, dropping the ``<?xml ?>`` prolog.

    ElementTree refuses an encoding declaration on a ``str``; since we have
    already decoded by BOM, removing the prolog is both necessary and harmless.
    Malformed XML raises ``ValueError`` (``ET.ParseError`` is a ``SyntaxError``,
    which callers would not expect from a data parser).
    """
    try:
        return ET.fromstring(_PROLOG.sub("", text, count=1).lstrip("﻿").lstrip())
    except ET.ParseError as exc:
        raise ValueError(f"malformed XML ({exc})") from exc


def local(tag: str) -> str:
    """Strip a ``{namespace}`` prefix from an element tag."""
    return tag.rsplit("}", 1)[-1]


def find(el: ET.Element, name: str) -> ET.Element | None:
    for child in el.iter():
        if local(child.tag) == name:
            return child
    return None


def findall(el: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in el.iter() if local(child.tag) == name]


def child_text(el: ET.Element, name: str) -> str | None:
    for child in el:
        if local(child.tag) == name:
            return (child.text or "").strip() or None
    return None
