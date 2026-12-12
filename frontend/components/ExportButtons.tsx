"use client";

import { API_BASE } from "@/lib/api";
import { getChecks } from "@/lib/checks";
import { useT } from "@/lib/i18n";
import type { FlightRequest } from "@/lib/types";

async function openRendered(format: "html" | "pdf", flight: FlightRequest) {
  try {
    const params = new URLSearchParams();
    for (const key of getChecks()) params.append("checked", key);
    const qs = params.toString();
    const query = qs ? `?${qs}` : "";
    const res = await fetch(`${API_BASE}/briefing.${format}${query}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(flight),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      alert(body.detail || `Could not render ${format.toUpperCase()}`);
      return;
    }
    window.open(URL.createObjectURL(await res.blob()), "_blank");
  } catch {
    alert(`Backend unreachable — start it on ${API_BASE}`);
  }
}

/** "Open HTML" / "Download PDF" buttons; `layout` picks the sidebar or the mobile variant. */
export default function ExportButtons({
  flight,
  enabled,
  layout,
}: Readonly<{
  /** The flight that produced the shown briefing (not the live form). */
  flight: FlightRequest | null;
  enabled: boolean;
  layout: "sidebar" | "mobile";
}>) {
  const { t } = useT();
  const mobile = layout === "mobile";
  const active = enabled && flight !== null;
  const btn = `${mobile ? "flex-1 " : ""}rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--ink)] transition hover:border-[var(--accent)]/60 disabled:opacity-40`;
  return (
    <div className={mobile ? "mt-6 flex gap-2 lg:hidden" : "mt-2 flex flex-col gap-2"}>
      <button onClick={() => flight && openRendered("html", flight)} disabled={!active} className={btn}>
        {t("open_html")}
      </button>
      <button onClick={() => flight && openRendered("pdf", flight)} disabled={!active} className={btn}>
        {t("download_pdf")}
      </button>
    </div>
  );
}
