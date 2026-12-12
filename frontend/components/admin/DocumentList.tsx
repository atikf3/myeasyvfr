"use client";

import { useState } from "react";
import type { AdminDoc } from "@/lib/adminApi";
import { useT } from "@/lib/i18n";

export const fmtDay = (iso: string | null) => (iso ? iso.slice(0, 10) : "");
export const fmtStamp = (iso: string | null) =>
  iso ? `${iso.slice(0, 16).replace("T", " ")} UTC` : "";

export function VerifiedBadge({ doc }: Readonly<{ doc: AdminDoc }>) {
  const { t } = useT();
  if (doc.verified === null) {
    return <span className="text-[11px] text-[var(--muted)]">{t("admin_verified_na")}</span>;
  }
  if (!doc.verified) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--caution)]/15 px-2 py-0.5 text-[11px] font-bold text-[var(--caution)] ring-1 ring-[var(--caution)]/40">
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--caution)]" />
        {t("admin_not_verified")}
      </span>
    );
  }
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full bg-[var(--ok)]/15 px-2 py-0.5 text-[11px] font-bold text-[var(--ok)] ring-1 ring-[var(--ok)]/40"
      title={doc.verified_source ?? undefined}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-[var(--ok)]" />
      {doc.verified_by
        ? t("admin_verified_by", { who: doc.verified_by, date: fmtDay(doc.verified_at) })
        : t("admin_verified_file")}
    </span>
  );
}

interface Props {
  docs: AdminDoc[];
  selected: { kind: string; key: string } | null;
  onSelect: (kind: string, key: string) => void;
  onCreateClub: (icao: string) => void;
  onExport: () => void;
}

export default function DocumentList({ docs, selected, onSelect, onCreateClub, onExport }: Readonly<Props>) {
  const { t } = useT();
  const [icao, setIcao] = useState("");
  const validIcao = /^[A-Z]{4}$/.test(icao);

  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-sm font-bold uppercase tracking-wide">{t("admin_documents")}</h2>
        <button
          onClick={onExport}
          className="rounded-lg border border-[var(--line)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)]"
        >
          {t("admin_export")}
        </button>
      </div>

      <ul className="space-y-2">
        {docs.map((d) => {
          const isSel = selected?.kind === d.kind && selected?.key === d.key;
          return (
            <li key={`${d.kind}/${d.key}`}>
              <button
                onClick={() => onSelect(d.kind, d.key)}
                aria-current={isSel}
                className={`w-full rounded-xl border p-3 text-left transition ${
                  isSel
                    ? "border-[var(--accent)] bg-[var(--accent)]/10"
                    : "border-[var(--line)] bg-[var(--panel-2)] hover:border-[var(--accent)]/60"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wide text-[var(--muted)]">
                    {t(`admin_kind_${d.kind}`)}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                      d.source === "override"
                        ? "bg-[var(--accent)]/15 text-[var(--accent)]"
                        : "bg-[var(--info)]/15 text-[var(--muted)]"
                    }`}
                  >
                    {t(d.source === "override" ? "admin_origin_override" : "admin_origin_file")}
                  </span>
                </div>
                <div className="mt-1 text-[13px] font-semibold">{d.label}</div>
                <div className="font-mono text-[11px] text-[var(--muted)]">{d.key}</div>
                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                  <VerifiedBadge doc={d} />
                  <span className="text-[11px] text-[var(--muted)]">
                    {d.updated_by
                      ? t("admin_updated_by", { who: d.updated_by, date: fmtStamp(d.updated_at) })
                      : t("admin_never_edited")}
                  </span>
                </div>
              </button>
            </li>
          );
        })}
      </ul>

      <form
        className="mt-4 border-t border-[var(--line)] pt-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (validIcao) { onCreateClub(icao); setIcao(""); }
        }}
      >
        <label className="mb-1 block text-[11px] font-medium uppercase tracking-wide text-[var(--muted)]">
          {t("admin_new_club")}
        </label>
        <div className="flex gap-2">
          <input
            value={icao}
            onChange={(e) => setIcao(e.target.value.toUpperCase().slice(0, 4))}
            placeholder="ICAO"
            maxLength={4}
            className="w-24 rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2 font-mono text-sm outline-none focus:border-[var(--accent)]"
          />
          <button
            type="submit"
            disabled={!validIcao}
            className="rounded-lg border border-[var(--line)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)] disabled:opacity-40"
          >
            {t("admin_create")}
          </button>
        </div>
      </form>
    </section>
  );
}
