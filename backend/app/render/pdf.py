"""Briefing rendering: Jinja2 -> HTML, and HTML -> PDF via WeasyPrint.

PDF generation degrades gracefully: if WeasyPrint's native libs (pango/cairo)
are missing, render_pdf raises PdfUnavailable and the API falls back to HTML.
HTML and JSON always work (spec section 3).
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..models.briefing import Briefing
from .compact import compact_items

_TEMPLATES = Path(__file__).parent / "templates"


class PdfUnavailable(RuntimeError):
    """Raised when WeasyPrint cannot load its native rendering libraries."""


@lru_cache
def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(_TEMPLATES),
        autoescape=select_autoescape(["html", "j2"]),
    )
    env.filters["compact"] = compact_items
    return env


# Fit-to-page levels for the PDF (spec sections 1 and 3: a single-page briefing
# sheet), least dense first. Levels only change presentation, in order of how
# little they cost the reader: drop resource links (they matter least on paper),
# shrink type a little, let long sections continue into the next column, then
# shrink type to a legibility floor (scale 0.75 = 6pt body text). Rows, notes
# and sources are never dropped or truncated: if even the densest level
# overflows, the PDF keeps every row and runs onto a second page (the header's
# verdict strip still sits on page 1).
FIT_LEVELS: tuple[dict, ...] = (
    {"scale": 1.00, "links": True, "split": False},
    {"scale": 1.00, "links": False, "split": False},
    {"scale": 0.92, "links": False, "split": False},
    {"scale": 0.92, "links": False, "split": True},
    {"scale": 0.84, "links": False, "split": True},
    {"scale": 0.75, "links": False, "split": True},
)


def render_html(
    briefing: Briefing,
    checked: list[str] | None = None,
    layout: dict | None = None,
) -> str:
    template = _env().get_template("briefing.html.j2")
    return template.render(b=briefing, checked=set(checked or []), layout=layout)


def _ensure_macos_lib_path() -> None:
    """On macOS, Homebrew libs (pango/cairo) live outside the default dlopen
    search path. Add /opt/homebrew/lib (Apple Silicon) / /usr/local/lib (Intel)
    so WeasyPrint can find them without the user exporting env vars."""
    if sys.platform != "darwin":
        return
    extra = "/opt/homebrew/lib:/usr/local/lib"
    current = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
    if extra not in current:
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = (
            f"{extra}:{current}" if current else extra
        )


def render_pdf(briefing: Briefing, checked: list[str] | None = None) -> bytes:
    _ensure_macos_lib_path()
    try:
        from weasyprint import HTML  # lazy: import only when a PDF is requested
    except OSError as exc:  # native libs missing
        raise PdfUnavailable(
            "WeasyPrint native libraries not found. Install them "
            "(macOS: `brew install pango`) to enable PDF output."
        ) from exc
    document, _level = _render_fitted(HTML, briefing, checked)
    return document.write_pdf()


def _render_fitted(html_cls, briefing: Briefing, checked: list[str] | None):
    """Pick the least dense FIT_LEVELS entry whose layout fits one page.

    Returns (document, level_index). Each layout pass costs ~1 s, so: try the
    full layout first (the common case, one pass), then binary-search the denser
    levels (page count never grows as density increases). Exposed for tests;
    render_pdf is the API.
    """
    docs: dict[int, object] = {}

    def fits(index: int) -> bool:
        if index not in docs:
            html = render_html(briefing, checked, layout=FIT_LEVELS[index])
            docs[index] = html_cls(string=html).render()
        return len(docs[index].pages) == 1

    if fits(0):
        return docs[0], 0
    lo, hi = 1, len(FIT_LEVELS) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if fits(mid):
            hi = mid
        else:
            lo = mid + 1
    fits(lo)  # densest level when nothing fits: keep every row, run onto page 2
    return docs[lo], lo
