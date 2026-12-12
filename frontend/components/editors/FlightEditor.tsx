"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import type {
  AircraftProfileSummary,
  FlightRequest,
  ImportedRoute,
  ImportedWaypoint,
  Leg,
  RadioFrequency,
} from "@/lib/types";
import { importRoute } from "@/lib/api";
import { Card, Field, NumberInput, TextInput, inputCls } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useRowKeys } from "@/lib/useRowKeys";

const RADIO_KINDS = [
  "ATIS", "GND", "TWR", "APP", "DEP", "INFO", "FIS", "CTR", "TMA",
  "EMERGENCY", "OTHER",
] as const;

// Leaflet touches `window`, so load the map client-side only.
const RouteMap = dynamic(() => import("@/components/RouteMap"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[var(--muted)]">
      Loading map…
    </div>
  ),
});

interface Props {
  flight: FlightRequest;
  patch: (f: Partial<FlightRequest>) => void;
  aircraft?: AircraftProfileSummary[];
  onSelectProfile?: (id: string) => void;
}

// Tail numbers in EFB files carry no dashes (e.g. "HBOJI"); our profile
// registrations do (e.g. "HB-OJI"). Normalise both sides before matching.
const normReg = (s: string) => s.replace(/[\s-]/g, "").toUpperCase();

export default function FlightEditor({
  flight,
  patch,
  aircraft,
  onSelectProfile,
}: Readonly<Props>) {
  const { t } = useT();
  const route = flight.route;
  const setRoute = (p: Partial<FlightRequest["route"]>) =>
    patch({ route: { ...route, ...p } });

  const fileRef = useRef<HTMLInputElement>(null);
  const [waypoints, setWaypoints] = useState<ImportedWaypoint[]>([]);
  const [importInfo, setImportInfo] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  const onImportFile = async (file: File) => {
    setImporting(true);
    setImportError(null);
    try {
      const res: ImportedRoute = await importRoute(file);
      const rp = res.route_patch;
      setRoute({
        departure: rp.departure ?? route.departure,
        destination: rp.destination ?? route.destination,
        legs: rp.legs,
        ...(rp.mag_var_deg !== undefined ? { mag_var_deg: rp.mag_var_deg } : {}),
        ...(rp.cruise_altitude_ft !== undefined
          ? { cruise_altitude_ft: rp.cruise_altitude_ft }
          : {}),
      });
      setWaypoints(res.waypoints);
      // Auto-select the matching aircraft profile by tail number, if any.
      let aircraftNote = "";
      if (res.tail_number && aircraft && onSelectProfile) {
        const tail = normReg(res.tail_number);
        const match = aircraft.find((a) => normReg(a.registration) === tail);
        if (match) {
          onSelectProfile(match.id);
          aircraftNote = ` · aircraft ${match.registration}`;
        }
      }
      const magNote = res.mag_var_available ? "" : " · mag-var unavailable, set manually";
      const nameNote = res.name ? ` · ${res.name}` : "";
      setImportInfo(
        `${res.source}${nameNote} · ${res.waypoints.length} waypoints · ${res.total_distance_nm} nm${aircraftNote}${magNote}`,
      );
    } catch (e) {
      setImportError(e instanceof Error ? e.message : "Import failed");
    } finally {
      setImporting(false);
    }
  };

  const setLeg = (i: number, p: Partial<Leg>) =>
    setRoute({ legs: route.legs.map((l, j) => (j === i ? { ...l, ...p } : l)) });
  const addLeg = () =>
    setRoute({
      legs: [
        ...route.legs,
        { from_wp: "", to_wp: "", true_course_deg: 0, distance_nm: 1 },
      ],
    });
  const legKeys = useRowKeys(route.legs.length);
  const removeLeg = (i: number) => {
    legKeys.removeKey(i);
    setRoute({ legs: route.legs.filter((_, j) => j !== i) });
  };

  const freqs = route.frequencies ?? [];
  const setFreq = (i: number, p: Partial<RadioFrequency>) =>
    setRoute({ frequencies: freqs.map((f, j) => (j === i ? { ...f, ...p } : f)) });
  const addFreq = () =>
    setRoute({
      frequencies: [
        ...freqs,
        { name: "", frequency_mhz: "", kind: "TWR", leg: "", note: "" },
      ],
    });
  const freqKeys = useRowKeys(freqs.length);
  const removeFreq = (i: number) => {
    freqKeys.removeKey(i);
    setRoute({ frequencies: freqs.filter((_, j) => j !== i) });
  };

  return (
    <div className="space-y-5">
      <Card
        title={t("import_route_title")}
        subtitle={t("import_route_subtitle")}
      >
        <input
          ref={fileRef}
          type="file"
          accept=".fpl,.gpx,application/xml,text/xml"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void onImportFile(f);
            e.target.value = ""; // allow re-importing the same file
          }}
        />
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={importing}
            className="rounded-lg bg-[var(--accent)] px-4 py-2 text-[13px] font-bold text-white shadow-lg shadow-[var(--accent)]/20 transition hover:brightness-110 disabled:opacity-50"
          >
            {importing ? t("importing") : t("import_button")}
          </button>
          {importInfo && (
            <span className="text-[12px] text-[var(--muted)]">{importInfo}</span>
          )}
        </div>
        {importError && (
          <p className="mt-2 text-[12px] text-[var(--nogo)]">{importError}</p>
        )}
        {waypoints.length > 0 && (
          <div className="mt-4 h-[320px] overflow-hidden rounded-xl border border-[var(--line)]">
            <RouteMap waypoints={waypoints} />
          </div>
        )}
        <p className="mt-3 text-[11px] text-[var(--muted)]">
          {t("import_note")}
        </p>
      </Card>

      <Card title={t("flight_title")} subtitle={t("flight_subtitle")}>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label={t("departure")}>
            <TextInput
              value={route.departure}
              onChange={(e) => setRoute({ departure: e.target.value.toUpperCase() })}
            />
          </Field>
          <Field label={t("destination")}>
            <TextInput
              value={route.destination}
              onChange={(e) => setRoute({ destination: e.target.value.toUpperCase() })}
            />
          </Field>
          <Field label={t("alternate")}>
            <TextInput
              value={route.alternate ?? ""}
              onChange={(e) =>
                setRoute({ alternate: e.target.value.toUpperCase() || null })
              }
            />
          </Field>
        </div>
        <div className="mt-3">
          <Field label={t("etd_utc")}>
            <TextInput
              type="datetime-local"
              value={flight.etd_local}
              onChange={(e) => patch({ etd_local: e.target.value })}
            />
          </Field>
        </div>
      </Card>

      <Card title={t("legs_title")} subtitle={t("legs_subtitle")}>
        {/* column headers */}
        <div className="mb-1 hidden grid-cols-[1fr_1fr_4.5rem_4.5rem_2rem] gap-2 px-1 sm:grid">
          {[t("from"), t("to"), t("tc"), t("dist_nm"), ""].map((h) => (
            <span
              key={h}
              className="text-[10px] font-medium uppercase tracking-wide text-[var(--muted)]"
            >
              {h}
            </span>
          ))}
        </div>
        <div className="space-y-2">
          {route.legs.map((leg, i) => (
            <div
              key={legKeys.keys[i]}
              className="grid grid-cols-2 gap-2 sm:grid-cols-[1fr_1fr_4.5rem_4.5rem_2rem]"
            >
              <TextInput
                placeholder="from"
                value={leg.from_wp}
                onChange={(e) => setLeg(i, { from_wp: e.target.value })}
              />
              <TextInput
                placeholder="to"
                value={leg.to_wp}
                onChange={(e) => setLeg(i, { to_wp: e.target.value })}
              />
              <NumberInput
                value={leg.true_course_deg}
                min={0}
                step={1}
                onChange={(v) => setLeg(i, { true_course_deg: v ?? 0 })}
              />
              <NumberInput
                value={leg.distance_nm}
                min={0}
                step={1}
                onChange={(v) => setLeg(i, { distance_nm: v ?? 0 })}
              />
              <button
                type="button"
                onClick={() => removeLeg(i)}
                className="flex items-center justify-center rounded-lg border border-[var(--line)] text-[var(--muted)] transition hover:border-[var(--nogo)]/50 hover:text-[var(--nogo)]"
                aria-label={t("remove_leg")}
              >
                ×
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          onClick={addLeg}
          className="mt-3 text-[12px] font-medium text-[var(--accent)] hover:underline"
        >
          {t("add_leg")}
        </button>
      </Card>

      <Card
        title={t("radio_title")}
        subtitle={t("radio_subtitle")}
      >
        {/* column headers */}
        <div className="mb-1 hidden grid-cols-[1.3fr_4.5rem_5rem_1fr_1.6fr_2rem] gap-2 px-1 sm:grid">
          {[t("radio_name"), t("radio_mhz"), t("radio_type"), t("radio_where"), t("radio_clearance"), ""].map((h) => (
            <span
              key={h}
              className="text-[10px] font-medium uppercase tracking-wide text-[var(--muted)]"
            >
              {h}
            </span>
          ))}
        </div>
        <div className="space-y-2">
          {freqs.map((f, i) => (
            <div
              key={freqKeys.keys[i]}
              className="grid grid-cols-2 gap-2 sm:grid-cols-[1.3fr_4.5rem_5rem_1fr_1.6fr_2rem]"
            >
              <TextInput
                placeholder="Bern Tower"
                value={f.name}
                onChange={(e) => setFreq(i, { name: e.target.value })}
              />
              <TextInput
                placeholder="118.275"
                value={f.frequency_mhz}
                onChange={(e) => setFreq(i, { frequency_mhz: e.target.value })}
              />
              <select
                value={f.kind}
                onChange={(e) => setFreq(i, { kind: e.target.value })}
                className={inputCls}
              >
                {RADIO_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
              <TextInput
                placeholder="Bern TMA"
                value={f.leg ?? ""}
                onChange={(e) => setFreq(i, { leg: e.target.value || null })}
              />
              <TextInput
                placeholder="request clearance"
                value={f.note ?? ""}
                onChange={(e) => setFreq(i, { note: e.target.value || null })}
              />
              <button
                type="button"
                onClick={() => removeFreq(i)}
                className="flex items-center justify-center rounded-lg border border-[var(--line)] text-[var(--muted)] transition hover:border-[var(--nogo)]/50 hover:text-[var(--nogo)]"
                aria-label={t("remove_frequency")}
              >
                ×
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          onClick={addFreq}
          className="mt-3 text-[12px] font-medium text-[var(--accent)] hover:underline"
        >
          {t("add_frequency")}
        </button>
      </Card>

      <Card title={t("cruise_wind_title")} subtitle={t("cruise_wind_subtitle")}>
        <div className="grid grid-cols-2 gap-3">
          <Field label={t("cruise_tas")}>
            <NumberInput
              value={route.cruise_tas_kt}
              onChange={(v) => setRoute({ cruise_tas_kt: v ?? 0 })}
            />
          </Field>
          <Field label={t("cruise_alt")}>
            <NumberInput
              value={route.cruise_altitude_ft}
              onChange={(v) => setRoute({ cruise_altitude_ft: v ?? 0 })}
            />
          </Field>
          <Field label={t("wind_dir")}>
            <NumberInput
              value={route.wind_dir_deg}
              onChange={(v) => setRoute({ wind_dir_deg: v ?? 0 })}
            />
          </Field>
          <Field label={t("wind_speed")}>
            <NumberInput
              value={route.wind_speed_kt}
              onChange={(v) => setRoute({ wind_speed_kt: v ?? 0 })}
            />
          </Field>
          <Field label={t("mag_var")} hint={t("mag_var_hint")}>
            <NumberInput
              value={route.mag_var_deg}
              step={0.5}
              onChange={(v) => setRoute({ mag_var_deg: v ?? 0 })}
            />
          </Field>
        </div>
      </Card>
    </div>
  );
}
