"use client";

import type { Briefing, BriefingSection, SectionTable } from "@/lib/types";
import { checkKey, toggleCheck, useChecks } from "@/lib/checks";
import { flagMeta, FlagPill } from "./flags";
import { useT } from "@/lib/i18n";
import { safeHref } from "@/lib/safeUrl";
import { formatZ, useNotam } from "@/lib/notam";

/** Manual NOTAM confirmation, shown on the NOTAM card when the source was not retrieved. */
function NotamConfirm() {
  const { t } = useT();
  const notam = useNotam();
  if (!notam) return null;
  const on = !!notam.confirmedAt;
  return (
    <div className="mt-3 space-y-2 rounded-lg border border-[var(--line)] bg-[var(--panel-2)] p-3">
      <p className="text-[12px] text-[var(--muted)]">{t("notam_intro")}</p>
      <a
        href="https://www.skybriefing.com/"
        target="_blank"
        rel="noreferrer"
        className="inline-block rounded-lg bg-[var(--accent)] px-3 py-2 text-[12px] font-bold text-white transition hover:brightness-110"
      >
        {t("notam_open_skybriefing")}
      </a>
      <label className="flex cursor-pointer items-start gap-2 text-[13px] text-[var(--ink)]">
        <input
          type="checkbox"
          checked={on}
          onChange={(e) => notam.setConfirmed(e.target.checked)}
          className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--ok)]"
        />
        <span>
          {t("notam_checked_label")}
          {notam.confirmedAt && (
            <span className="ml-2 text-[11px] text-[var(--muted)]">
              {t("notam_confirmed_at", { time: formatZ(notam.confirmedAt) })}
            </span>
          )}
        </span>
      </label>
      {!on && notam.expired && (
        <p className="text-[11px] font-medium text-[var(--caution)]">⚠ {t("notam_expired_hint")}</p>
      )}
    </div>
  );
}

function ResourceChips({ section }: Readonly<{ section: BriefingSection }>) {
  if (!section.resources?.length) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-1.5">
      {section.resources.map((r) => {
        const href = safeHref(r.url);
        if (!href) return null;
        return (
        <a
          key={r.label + r.url}
          href={href}
          target="_blank"
          rel="noreferrer"
          className="rounded-md border border-[var(--line)] bg-[var(--panel-2)] px-2 py-1 text-[11px] text-[var(--accent)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--accent)]/10"
        >
          {r.label} ↗
        </a>
        );
      })}
    </div>
  );
}

/** Pair each entry with a content-derived key, suffixed on repeats so it stays unique. */
function keyed<T>(list: T[], base: (x: T) => string): { key: string; item: T }[] {
  const seen = new Map<string, number>();
  return list.map((item) => {
    const b = base(item);
    const n = seen.get(b) ?? 0;
    seen.set(b, n + 1);
    return { key: n ? `${b}#${n}` : b, item };
  });
}

function TableView({ table }: Readonly<{ table: SectionTable }>) {
  // First column is the label (left, may wrap); the rest are figures (right, tabular
  // digits, never wrapped). Fits a phone without sideways scrolling; scrolls if not.
  const cell = (i: number) =>
    i === 0 ? "text-left" : "whitespace-nowrap text-right tabular-nums";
  const cols = keyed(table.columns, (c) => c);
  const unitCells = table.units ? keyed(table.units, (u) => u) : [];
  const rows = keyed(table.rows, (row) => row.join("|"));
  return (
    <div className="-mx-1 overflow-x-auto">
      <table className="w-full border-collapse text-[11px] sm:text-[12px]">
        <thead>
          <tr className="text-[11px] font-semibold text-[var(--muted)]">
            {cols.map(({ key, item: c }, i) => (
              <th key={key} className={`px-0.5 pt-1 sm:px-1 ${cell(i)}`}>{c}</th>
            ))}
          </tr>
          {table.units && (
            <tr className="border-b border-[var(--line)] text-[10px] text-[var(--muted)]">
              {unitCells.map(({ key, item: u }, i) => (
                <th key={key} className={`px-0.5 pb-1 font-normal sm:px-1 ${cell(i)}`}>{u}</th>
              ))}
            </tr>
          )}
        </thead>
        <tbody className="divide-y divide-[var(--line)]/60">
          {rows.map(({ key: rowKey, item: row }) => (
            <tr key={rowKey}>
              {cols.map(({ key }, i) => (
                <td
                  key={key}
                  className={`px-0.5 py-1.5 sm:px-1 ${cell(i)} ${
                    i === 0 ? "text-[var(--muted)]" : "font-medium text-[var(--ink)]"
                  }`}
                >
                  {row[i]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {table.footer && (
          <tfoot>
            <tr className="border-t border-[var(--ink)]/40 font-semibold text-[var(--ink)]">
              {cols.map(({ key }, i) => (
                <td key={key} className={`px-0.5 py-1.5 sm:px-1 ${cell(i)}`}>{table.footer?.[i]}</td>
              ))}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

export function SectionCard({ section }: Readonly<{ section: BriefingSection }>) {
  const m = flagMeta(section.flag);
  const checks = useChecks();
  const { t } = useT();
  const notam = useNotam();
  return (
    <section className="flex flex-col rounded-xl border border-[var(--line)] bg-[var(--panel)] p-4 shadow-sm">
      <header className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-[var(--ink)]">{section.title}</h3>
        <FlagPill flag={section.flag} />
      </header>

      <div className="flex-1">
        {section.table ? (
          <TableView table={section.table} />
        ) : (
        <dl className="divide-y divide-[var(--line)]/60">
          {keyed(section.items, (it) => `${it.label}|${it.value}|${it.note}`).map(({ key: itemKey, item }) => {
            const key = item.checkable ? checkKey(section.title, item.label ?? "") : null;
            const done = key ? checks.has(key) : false;
            return (
              <div key={itemKey} className="py-1.5">
                <div className="flex items-baseline justify-between gap-3">
                  <dt className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                    {key && (
                      <button
                        type="button"
                        onClick={() => toggleCheck(key)}
                        aria-pressed={done}
                        title={done ? "Mark not done" : "Mark as CHECK"}
                        className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] font-bold transition ${
                          done
                            ? "border-[var(--ok)] bg-[var(--ok)] text-white"
                            : "border-[var(--line)] text-transparent hover:border-[var(--ok)]"
                        }`}
                      >
                        ✓
                      </button>
                    )}
                    {item.label}
                  </dt>
                  <dd className="flex items-baseline gap-2 text-right">
                    <span className="text-[13px] font-medium text-[var(--ink)]">
                      {item.value}
                    </span>
                    {done && (
                      <span className="rounded-full bg-[var(--ok)] px-1.5 py-0.5 text-[9px] font-bold tracking-wide text-white">
                        CHECK
                      </span>
                    )}
                    {item.threshold && (
                      <span className="text-[11px] text-[var(--muted)]">
                        {item.threshold}
                      </span>
                    )}
                    {item.flag && (
                      <span className={`text-[10px] font-bold ${flagMeta(item.flag).text}`}>
                        {item.flag}
                      </span>
                    )}
                  </dd>
                </div>
                {item.note && (
                  <p className="mt-0.5 text-[11px] italic text-[var(--muted)]">{item.note}</p>
                )}
              </div>
            );
          })}
        </dl>
        )}
      </div>

      {section.title.startsWith("NOTAM") && (!section.available || !!notam?.confirmedAt) && (
        <NotamConfirm />
      )}

      {!section.available && (
        <p
          className={`mt-2 rounded-md ${m.bg} px-2 py-1 text-[11px] font-medium text-[var(--caution)]`}
        >
          ⚠ {section.note || t("source_unavailable")}
        </p>
      )}

      <ResourceChips section={section} />

      {section.source && (
        <p className="mt-3 border-t border-[var(--line)]/60 pt-2 text-[10px] text-[var(--muted)]">
          {section.source}
        </p>
      )}
    </section>
  );
}

/** Render a subset of a briefing's sections (used inline in editor tabs). */
export function SectionResults({
  briefing,
  titles,
}: Readonly<{
  briefing: Briefing;
  titles: string[];
}>) {
  const sections = briefing.sections.filter((s) =>
    titles.some((t) => s.title.startsWith(t)),
  );
  if (!sections.length) return null;
  return (
    <div className="grid grid-cols-1 gap-3">
      {sections.map((s) => (
        <SectionCard key={s.title} section={s} />
      ))}
    </div>
  );
}

export default function BriefingView({ briefing }: Readonly<{ briefing: Briefing }>) {
  const { t } = useT();
  const generated = new Date(briefing.generated_at);
  // Sections that could not be checked (source unavailable / out of coverage).
  const unchecked = briefing.sections
    .filter((s) => s.flag === "INCOMPLETE")
    .map((s) => s.title.split(" (")[0]);
  return (
    <div className="space-y-4">
      <div className="flex flex-col items-start justify-between gap-2 rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-5 sm:flex-row sm:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight">{briefing.aircraft_label}</h2>
          <p className="text-[12px] text-[var(--muted)]">
            {t("briefing_generated", { date: generated.toUTCString().replace("GMT", "UTC") })}
          </p>
        </div>
      </div>

      {unchecked.length > 0 && (
        <div className="rounded-xl border border-[var(--incomplete)]/50 bg-[var(--incomplete)]/10 px-4 py-3 text-[13px] font-medium text-[var(--incomplete)]">
          {t("not_checked", { sections: unchecked.join(", ") })}
        </div>
      )}

      {briefing.demo_data && (
        <div className="rounded-xl border border-[var(--caution)]/50 bg-[var(--caution)]/10 px-4 py-3 text-[13px] font-medium text-[var(--caution)]">
          {t("demo_data_warning")}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3">
        {briefing.sections.map((s) => (
          <SectionCard key={s.title} section={s} />
        ))}
      </div>

      <p className="rounded-xl border border-[var(--line)] bg-[var(--panel)] px-4 py-3 text-[12px] leading-relaxed text-[var(--muted)]">
        {briefing.disclaimer}
      </p>
    </div>
  );
}
