# myEasyVFR — backend

Lightweight VFR flight-briefing assistant for Swiss student and club pilots.
See the root `CLAUDE.md` for the full brief.

## Quick start

```bash
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
uv run pytest                       # deterministic engine tests (safety-relevant)
uv run uvicorn app.main:app --reload
```

Then `POST /briefing` with a `FlightRequest`, or open the demo at `GET /briefing/demo`.

## Layout

```
app/
  models/    Pydantic models (aircraft, flight, briefing, weather, account)
  engine/    Layer A — pure, no I/O (weight_balance, fuel, navlog, minima)
  ingest/    Layer B/C — data behind interfaces (weather, dabs, skybriefing)
  resources/ curated per-step deep-links (ch_vfr_links.yaml)
  assemble/  briefing orchestrator
  render/    Jinja2 template + WeasyPrint PDF
  config/    aircraft / minima / club profiles (YAML)
```

## Notes

- WeasyPrint needs system libs (pango, cairo, gdk-pixbuf). On macOS:
  `brew install pango`. PDF rendering degrades gracefully if they are missing;
  HTML and JSON always work.
- The deterministic engine (`app/engine`) is the safety-relevant core and is
  covered by `tests/`.
