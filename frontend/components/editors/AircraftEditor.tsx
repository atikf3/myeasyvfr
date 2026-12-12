"use client";

import type {
  Aircraft,
  AircraftProfileDetail,
  AircraftProfileSummary,
  FlightRequest,
} from "@/lib/types";
import { Card, Field, NumberInput, TextInput, labelCls } from "@/components/ui";
import {
  displayToLb,
  lbToDisplay,
  roundDisplay,
  type WeightUnit,
} from "@/lib/units";
import { useT } from "@/lib/i18n";
import { useRowKeys } from "@/lib/useRowKeys";

interface Props {
  flight: FlightRequest;
  patch: (f: Partial<FlightRequest>) => void;
  profiles: AircraftProfileSummary[];
  detail: AircraftProfileDetail | null;
  unit: WeightUnit;
  onSelectProfile: (id: string) => void;
}

// Weight field bound to a lb-canonical value but shown/entered in `unit`.
function WeightField({
  label,
  lb,
  onLb,
  unit,
}: Readonly<{
  label: string;
  lb: number;
  onLb: (lb: number) => void;
  unit: WeightUnit;
}>) {
  return (
    <Field label={`${label} (${unit})`}>
      <NumberInput
        value={roundDisplay(lbToDisplay(lb, unit), unit)}
        step={unit === "kg" ? 0.5 : 1}
        onChange={(v) => onLb(displayToLb(v ?? 0, unit))}
      />
    </Field>
  );
}

export default function AircraftEditor({
  flight,
  patch,
  profiles,
  detail,
  unit,
  onSelectProfile,
}: Readonly<Props>) {
  // The effective aircraft being edited: the override if the user has touched
  // anything, otherwise the stored profile's figures.
  const { t } = useT();
  const ac: Aircraft | null = flight.aircraft_override ?? detail?.aircraft ?? null;
  const edited = flight.aircraft_override !== null;
  const stationKeys = useRowKeys(ac?.stations.length ?? 0);
  const vertexKeys = useRowKeys(ac?.cg_envelope.vertices.length ?? 0);

  const editAc = (p: Partial<Aircraft>) => {
    if (!ac) return;
    patch({ aircraft_override: { ...ac, ...p } });
  };
  const resetToProfile = () => patch({ aircraft_override: null });

  if (!ac) {
    return (
      <Card title={t("nav_aircraft")}>
        <p className="text-sm text-[var(--muted)]">{t("loading_aircraft")}</p>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <Card
        title={t("aircraft_profile_title")}
        subtitle={t("aircraft_profile_subtitle")}
      >
        <Field label={t("profile_label")}>
          <select
            className="w-full rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2 text-sm text-[var(--ink)] outline-none focus:border-[var(--accent)]"
            value={flight.aircraft_profile_id}
            onChange={(e) => onSelectProfile(e.target.value)}
          >
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.registration} — {p.type}
                {p.verified ? "" : ` ${t("demo_label")}`}
              </option>
            ))}
          </select>
        </Field>
        <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2">
          <span className="text-[11px] text-[var(--muted)]">
            {edited
              ? t("editing_private_copy")
              : detail?.source || t("community_profile")}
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

      <Card title={t("identity_figures")}>
        <div className="grid grid-cols-2 gap-3">
          <Field label={t("registration")}>
            <TextInput
              value={ac.registration}
              onChange={(e) => editAc({ registration: e.target.value.toUpperCase() })}
            />
          </Field>
          <Field label={t("type")}>
            <TextInput value={ac.type} onChange={(e) => editAc({ type: e.target.value })} />
          </Field>
          <WeightField
            label={t("empty_weight")}
            lb={ac.empty_weight_lb}
            onLb={(lb) => editAc({ empty_weight_lb: lb })}
            unit={unit}
          />
          <Field label={t("empty_arm")}>
            <NumberInput
              value={ac.empty_arm_in}
              step={0.1}
              onChange={(v) => editAc({ empty_arm_in: v ?? 0 })}
            />
          </Field>
          <WeightField label={t("mtow")} lb={ac.mtow_lb} onLb={(lb) => editAc({ mtow_lb: lb })} unit={unit} />
          <Field label={t("fuel_burn")}>
            <NumberInput
              value={ac.fuel_burn_gph}
              step={0.1}
              onChange={(v) => editAc({ fuel_burn_gph: v ?? 0 })}
            />
          </Field>
          <Field label={t("usable_fuel")}>
            <NumberInput
              value={ac.usable_fuel_usg}
              step={0.1}
              onChange={(v) => editAc({ usable_fuel_usg: v ?? 0 })}
            />
          </Field>
          <Field label={t("fuel_arm")}>
            <NumberInput
              value={ac.fuel_arm_in}
              step={0.1}
              onChange={(v) => editAc({ fuel_arm_in: v ?? 0 })}
            />
          </Field>
        </div>
      </Card>

      <Card title={t("stations_title")} subtitle={t("stations_subtitle")}>
        <div className="mb-1 hidden grid-cols-[1fr_4.5rem_5rem_2rem] gap-2 px-1 sm:grid">
          {[t("radio_name"), t("arm_in"), t("max_unit", { unit }), ""].map((h) => (
            <span key={h} className={labelCls + " mb-0"}>
              {h}
            </span>
          ))}
        </div>
        <div className="space-y-2">
          {ac.stations.map((s, i) => (
            <div
              key={stationKeys.keys[i]}
              className="grid grid-cols-2 gap-2 sm:grid-cols-[1fr_4.5rem_5rem_2rem]"
            >
              <TextInput
                value={s.name}
                onChange={(e) =>
                  editAc({
                    stations: ac.stations.map((x, j) =>
                      j === i ? { ...x, name: e.target.value } : x,
                    ),
                  })
                }
              />
              <NumberInput
                value={s.arm_in}
                step={0.1}
                onChange={(v) =>
                  editAc({
                    stations: ac.stations.map((x, j) =>
                      j === i ? { ...x, arm_in: v ?? 0 } : x,
                    ),
                  })
                }
              />
              <NumberInput
                value={
                  s.max_weight_lb === null
                    ? null
                    : roundDisplay(lbToDisplay(s.max_weight_lb, unit), unit)
                }
                placeholder="—"
                onChange={(v) =>
                  editAc({
                    stations: ac.stations.map((x, j) =>
                      j === i
                        ? {
                            ...x,
                            max_weight_lb: v === null ? null : displayToLb(v, unit),
                          }
                        : x,
                    ),
                  })
                }
              />
              <button
                type="button"
                onClick={() => {
                  stationKeys.removeKey(i);
                  editAc({ stations: ac.stations.filter((_, j) => j !== i) });
                }}
                className="flex items-center justify-center rounded-lg border border-[var(--line)] text-[var(--muted)] transition hover:border-[var(--nogo)]/50 hover:text-[var(--nogo)]"
                aria-label={t("remove_station")}
              >
                ×
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          onClick={() =>
            editAc({
              stations: [
                ...ac.stations,
                { name: "new_station", arm_in: 0, max_weight_lb: null },
              ],
            })
          }
          className="mt-3 text-[12px] font-medium text-[var(--accent)] hover:underline"
        >
          {t("add_station")}
        </button>
      </Card>

      <Card
        title={t("cg_envelope_title")}
        subtitle={t("cg_envelope_subtitle")}
      >
        <div className="mb-1 grid grid-cols-[1fr_1fr_2rem] gap-2 px-1">
          {[t("weight_lb"), t("cg_in"), ""].map((h) => (
            <span key={h} className={labelCls + " mb-0"}>
              {h}
            </span>
          ))}
        </div>
        <div className="space-y-2">
          {ac.cg_envelope.vertices.map((v, i) => (
            <div key={vertexKeys.keys[i]} className="grid grid-cols-[1fr_1fr_2rem] gap-2">
              <NumberInput
                value={v[0]}
                onChange={(nv) =>
                  editAc({
                    cg_envelope: {
                      vertices: ac.cg_envelope.vertices.map((x, j) =>
                        j === i ? [nv ?? 0, x[1]] : x,
                      ),
                    },
                  })
                }
              />
              <NumberInput
                value={v[1]}
                step={0.1}
                onChange={(nv) =>
                  editAc({
                    cg_envelope: {
                      vertices: ac.cg_envelope.vertices.map((x, j) =>
                        j === i ? [x[0], nv ?? 0] : x,
                      ),
                    },
                  })
                }
              />
              <button
                type="button"
                onClick={() => {
                  vertexKeys.removeKey(i);
                  editAc({
                    cg_envelope: {
                      vertices: ac.cg_envelope.vertices.filter((_, j) => j !== i),
                    },
                  });
                }}
                className="flex items-center justify-center rounded-lg border border-[var(--line)] text-[var(--muted)] transition hover:border-[var(--nogo)]/50 hover:text-[var(--nogo)]"
                aria-label={t("remove_vertex")}
              >
                ×
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          onClick={() =>
            editAc({
              cg_envelope: { vertices: [...ac.cg_envelope.vertices, [0, 0]] },
            })
          }
          className="mt-3 text-[12px] font-medium text-[var(--accent)] hover:underline"
        >
          {t("add_vertex")}
        </button>
      </Card>
    </div>
  );
}
