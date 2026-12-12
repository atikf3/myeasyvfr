# iOS share-sheet wrapper — scope

Status: **proposed / not built.** This documents the design for a true
"drop into myEasyVFR" experience on iPad, where a pilot exports a route in
ForeFlight / SkyDemon / AirNavPro / Garmin Pilot and taps **Share → myEasyVFR**
instead of going through Files + manual upload.

It builds on the existing, shipped flow (CHANGELOG 0.5.0): `POST /route/import`
already turns a `.fpl` / `.gpx` into legs + map waypoints. The wrapper only
changes how the file *reaches* that endpoint — no engine changes.

---

## 1. Why a native wrapper at all

The current import is **export → Save to Files → upload** in the web app. That
works everywhere with zero native code. The friction is the Files detour.

To appear *in the iOS share sheet* ("Open in myEasyVFR") you need an installed
app that registers as a recipient for the route file types. iOS Safari does not
expose a reliable Web Share **Target** API (Android does), so a PWA alone cannot
own this. Hence a thin native wrapper.

The wrapper is deliberately **thin**: a `WKWebView` hosting the existing Next.js
app, plus a Share Extension that captures the file and hands it to the web app.
All briefing logic stays server-side. No business logic is reimplemented in
Swift.

## 2. Architecture

```
ForeFlight / SkyDemon / AirNavPro / Garmin Pilot
        │  share .fpl / .gpx
        ▼
iOS Share Sheet  ──►  myEasyVFR Share Extension (Swift)
        │                   │ writes file to shared App Group container
        │                   │ opens host app via custom URL scheme
        ▼                   ▼
   Host app (WKWebView)  ──►  loads <app>/import?src=<file-id>
        │                          │ JS reads file (bridge) → POST /route/import
        ▼                          ▼
   existing route_patch + RouteMap render
```

Components:

1. **Host app** — single-screen iOS app wrapping the deployed web app in a
   `WKWebView`. Bundle id e.g. `ch.myeasyvfr.app`. Defines a custom URL scheme
   `myeasyvfr://` and an **App Group** (`group.ch.myeasyvfr`) shared with the
   extension.
2. **Share Extension** — `NSExtensionActivationRule` matching files with UTType
   `public.xml` / `public.data` and extensions `fpl`, `gpx`. On invoke: copy the
   attachment into the App Group container, then open
   `myeasyvfr://import?file=<uuid>.fpl`.
3. **JS bridge** — the host injects a `webkit.messageHandlers` bridge. On the
   `/import` route the web app asks the native side for the staged file bytes,
   then calls the existing `importRoute(file)` (`lib/api.ts`) → `POST
   /route/import`. From there it is identical to the manual upload path.

### UTI / document type registration

The pilot-facing requirement is that the route file's type is declared so iOS
offers the extension. `.gpx` maps to a public type; `.fpl` is app-specific, so
declare an **Exported Type Identifier** (e.g. `ch.myeasyvfr.fpl`, conforms to
`public.xml`) and list both under the extension's `NSExtensionActivationRule`
(`SUBQUERY` on `extensionItems`).

## 3. Minimal data flow (no new backend)

- Extension stages the file → App Group container (sandbox-shared with host).
- Host opens `myeasyvfr://import?file=…`; web `/import` route triggers the bridge.
- Bridge returns `Uint8Array`; web wraps it in a `File` and reuses
  `importRoute()`. **`POST /route/import` is unchanged.**

Fallback if the bridge is unavailable (e.g. app opened in plain Safari): the
`/import` route shows the normal file picker — graceful degradation, same as
today.

## 4. Work breakdown (estimate)

| # | Task | Notes |
|---|------|-------|
| 1 | Xcode project: host app + `WKWebView` loading deployed URL | ~0.5 day |
| 2 | Custom URL scheme + App Group + `/import` web route | ~0.5 day |
| 3 | Share Extension target, UTType/activation rules for `.fpl`/`.gpx` | ~1 day |
| 4 | File staging (extension → App Group) + JS bridge to read it | ~1 day |
| 5 | Wire bridge bytes → existing `importRoute()`; degrade to picker | ~0.5 day |
| 6 | Device testing with real ForeFlight/SkyDemon shares | ~1 day |
| 7 | App Store: signing, privacy nutrition labels, review | ~1–2 days incl. review wait |

Roughly **1 week** of focused work plus review latency. Apple Developer Program
membership (USD 99/yr) required to ship; a personal provisioning profile is
enough for on-device testing during development.

## 5. Decisions to confirm before building

- **Host strategy:** thin `WKWebView` wrapper (recommended — one codebase) vs a
  fuller native shell. Thin wrapper keeps all logic server-side.
- **Offline:** out of scope for v1. The wrapper assumes connectivity to the
  backend; the engine is server-side. Revisit only if clubs need ramp-side
  offline.
- **Android:** not needed for the iPad-first audience, but there the **Web Share
  Target API** in an installed PWA covers this with *no* native code — cheaper if
  Android ever matters.
- **Distribution:** public App Store vs internal (Ad Hoc / TestFlight for the
  Aéroclub de Lausanne pilot group first). TestFlight is the natural first step.

## 6. Guardrails (unchanged)

The wrapper does not touch the decision path. Imported geometry is still
computed server-side, labelled "verify against your chart," and TAS/wind/
aircraft/load remain pilot inputs. The native layer only moves a file; it makes
no airworthiness representation.
