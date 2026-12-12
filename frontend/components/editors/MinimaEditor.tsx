"use client";

import { useEffect, useState } from "react";
import type { FlightRequest, MinimaProfileDetail, MinimaProfileSummary } from "@/lib/types";
import { Card, Field, NumberInput } from "@/components/ui";
import { getMinimaProfileDetail } from "@/lib/api";
import { useT } from "@/lib/i18n";

interface Props {
  flight: FlightRequest;
  patch: (f: Partial<FlightRequest>) => void;
  profiles: MinimaProfileSummary[];
}

interface ThresholdField {
  key: string;
  labelKey: string;
  unit: string;
  step: number;
  hintKey?: string;
}

const THRESHOLD_FIELDS: ThresholdField[] = [
  { key: "visibility_min_km",    labelKey: "vis_min",         unit: "km",     step: 1 },
  { key: "ceiling_min_ft_agl",   labelKey: "ceiling_min",     unit: "ft AGL", step: 100 },
  { key: "wind_max_kt",          labelKey: "wind_max",        unit: "kt",     step: 1 },
  { key: "crosswind_max_kt",     labelKey: "crosswind_max",   unit: "kt",     step: 1 },
  { key: "gust_spread_max_kt",   labelKey: "gust_spread_max", unit: "kt",     step: 1 },
];

const BAND_FIELDS: ThresholdField[] = [
  { key: "visibility_caution_km",    labelKey: "vis_caution",      unit: "km",     step: 1,   hintKey: "caution_hint" },
  { key: "ceiling_caution_ft_agl",   labelKey: "ceiling_caution",  unit: "ft AGL", step: 100, hintKey: "caution_hint" },
  { key: "wind_caution_kt",          labelKey: "wind_caution",     unit: "kt",     step: 1 },
  { key: "crosswind_caution_kt",     labelKey: "crosswind_caution",unit: "kt",     step: 1 },
];

function ThreshRow({
  f,
  val,
  overridden,
  onSet,
}: Readonly<{
  f: ThresholdField;
  val: number | null;
  overridden: boolean;
  onSet: (key: string, val: number | null) => void;
}>) {
  const { t } = useT();
  let hint: string | undefined;
  if (overridden) hint = t("overridden");
  else if (f.hintKey) hint = t(f.hintKey);
  return (
    <Field label={`${t(f.labelKey)} (${f.unit})`} hint={hint}>
      <div className="flex gap-1">
        <NumberInput
          value={val}
          step={f.step}
          min={0}
          placeholder={t("profile_default")}
          onChange={(v) => onSet(f.key, v)}
        />
        {overridden && (
          <button
            type="button"
            onClick={() => onSet(f.key, null)}
            className="shrink-0 rounded-lg border border-[var(--line)] px-2 text-[11px] text-[var(--muted)] hover:border-[var(--accent)]/60 hover:text-[var(--accent)]"
            title={t("reset_field_to_profile")}
          >
            ↩
          </button>
        )}
      </div>
    </Field>
  );
}

export default function MinimaEditor({ flight, patch, profiles }: Readonly<Props>) {
  const { t } = useT();
  const [detail, setDetail] = useState<MinimaProfileDetail | null>(null);

  useEffect(() => {
    getMinimaProfileDetail(flight.minima_profile_id)
      .then(setDetail)
      .catch(() => setDetail(null));
  }, [flight.minima_profile_id]);

  const edited = flight.minima_override !== null;

  const profileVal = (key: string): number | null => {
    if (!detail) return null;
    const th = detail.thresholds;
    if (key in th) return th[key] as number;
    if (th.bands && key in th.bands) return (th.bands as Record<string, number>)[key] ?? null;
    return null;
  };

  const effectiveVal = (key: string): number | null => {
    if (flight.minima_override && key in flight.minima_override) {
      return flight.minima_override[key];
    }
    return profileVal(key);
  };

  const setThreshold = (key: string, val: number | null) => {
    const current = flight.minima_override ?? {};
    if (val === null) {
      const next = { ...current };
      delete next[key];
      patch({ minima_override: Object.keys(next).length ? next : null });
    } else {
      patch({ minima_override: { ...current, [key]: val } });
    }
  };

  const resetToProfile = () => patch({ minima_override: null });

  const isOverridden = (key: string) =>
    flight.minima_override != null && key in flight.minima_override;

  return (
    <div className="space-y-5">
      <Card
        title={t("vfr_minima_title")}
        subtitle={t("vfr_minima_subtitle")}
      >
        <Field label={t("minima_profile_label")}>
          <select
            className="w-full rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2 text-sm text-[var(--ink)] outline-none focus:border-[var(--accent)]"
            value={flight.minima_profile_id}
            onChange={(e) => {
              patch({ minima_profile_id: e.target.value, minima_override: null });
            }}
          >
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </Field>
        <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2">
          <span className="text-[11px] text-[var(--muted)]">
            {edited
              ? t("thresholds_overridden")
              : t("using_profile_defaults")}
          </span>
          {edited && (
            <button
              type="button"
              onClick={resetToProfile}
              className="shrink-0 text-[11px] font-medium text-[var(--accent)] hover:underline"
            >
              {t("reset_to_profile")}
            </button>
          )}
        </div>
      </Card>

      <Card title={t("hard_limits_title")} subtitle={t("hard_limits_subtitle")}>
        <div className="grid grid-cols-2 gap-3">
          {THRESHOLD_FIELDS.map((f) => (
            <ThreshRow
              key={f.key}
              f={f}
              val={effectiveVal(f.key)}
              overridden={isOverridden(f.key)}
              onSet={setThreshold}
            />
          ))}
        </div>
      </Card>

      <Card title={t("caution_bands_title")} subtitle={t("caution_bands_subtitle")}>
        <div className="grid grid-cols-2 gap-3">
          {BAND_FIELDS.map((f) => (
            <ThreshRow
              key={f.key}
              f={f}
              val={effectiveVal(f.key)}
              overridden={isOverridden(f.key)}
              onSet={setThreshold}
            />
          ))}
        </div>
        <p className="mt-3 text-[11px] text-[var(--muted)]">
          {t("weather_eval_note")}
        </p>
      </Card>
    </div>
  );
}
