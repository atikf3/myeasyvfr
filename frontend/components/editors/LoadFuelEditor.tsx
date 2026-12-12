"use client";

import type { FlightRequest, Station } from "@/lib/types";
import { Card, Field, NumberInput } from "@/components/ui";
import {
  displayToLb,
  lbToDisplay,
  roundDisplay,
  type WeightUnit,
} from "@/lib/units";
import { useT } from "@/lib/i18n";

interface Props {
  flight: FlightRequest;
  patch: (f: Partial<FlightRequest>) => void;
  stations: Station[];
  unit: WeightUnit;
}

const pretty = (name: string) =>
  name.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());

export default function LoadFuelEditor({ flight, patch, stations, unit }: Readonly<Props>) {
  const { t } = useT();
  const fp = flight.fuel_plan;
  const setLoad = (name: string, lb: number) =>
    patch({ load_lb: { ...flight.load_lb, [name]: lb } });
  const setPlan = (p: Partial<FlightRequest["fuel_plan"]>) =>
    patch({ fuel_plan: { ...fp, ...p } });

  return (
    <div className="space-y-5">
      <Card
        title={t("load_title")}
        subtitle={t("load_subtitle", { unit })}
      >
        <div className="grid grid-cols-2 gap-3">
          {stations.map((s) => {
            const lb = flight.load_lb[s.name] ?? 0;
            return (
              <Field
                key={s.name}
                label={`${pretty(s.name)} (${unit})`}
                hint={
                  s.max_weight_lb != null
                    ? t("max_weight", { n: String(roundDisplay(lbToDisplay(s.max_weight_lb, unit), unit)), unit })
                    : undefined
                }
              >
                <NumberInput
                  value={roundDisplay(lbToDisplay(lb, unit), unit)}
                  step={unit === "kg" ? 0.5 : 1}
                  min={0}
                  onChange={(v) => setLoad(s.name, displayToLb(v ?? 0, unit))}
                />
              </Field>
            );
          })}
        </div>
      </Card>

      <Card title={t("fuel_board_title")}>
        <Field label={t("fuel_loaded_label")} hint={t("fuel_loaded_hint")}>
          <NumberInput
            value={flight.fuel_usg}
            step={0.5}
            min={0}
            onChange={(v) => patch({ fuel_usg: v ?? 0 })}
          />
        </Field>
      </Card>

      <Card
        title={t("fuel_plan_title")}
        subtitle={t("fuel_plan_subtitle")}
      >
        <div className="grid grid-cols-2 gap-3">
          <Field
            label={t("trip_time")}
            hint={t("trip_time_hint")}
          >
            <NumberInput
              value={fp.trip_time_h}
              step={0.1}
              min={0}
              placeholder="auto"
              onChange={(v) => setPlan({ trip_time_h: v })}
            />
          </Field>
          <Field label={t("alternate_time")} hint={t("alternate_time_hint")}>
            <NumberInput
              value={fp.alternate_time_h}
              step={0.1}
              min={0}
              placeholder="0"
              onChange={(v) => setPlan({ alternate_time_h: v })}
            />
          </Field>
          <Field label={t("reserve_time")} hint={t("reserve_time_hint")}>
            <NumberInput
              value={fp.reserve_time_h}
              step={0.1}
              min={0}
              placeholder="0.5"
              onChange={(v) => setPlan({ reserve_time_h: v })}
            />
          </Field>
          <Field label={t("extra_fuel")} hint={t("extra_fuel_hint")}>
            <NumberInput
              value={fp.extra_usg}
              step={0.5}
              min={0}
              placeholder="0"
              onChange={(v) => setPlan({ extra_usg: v })}
            />
          </Field>
        </div>
      </Card>
    </div>
  );
}
