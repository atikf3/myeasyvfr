"use client";

import { useState } from "react";
import { deleteSavedRoute, getSavedRoute, saveRoute } from "@/lib/api";
import type { AuthUser } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import type { FlightRequest, SavedRouteSummary } from "@/lib/types";

interface Props {
  user: AuthUser | null;
  flight: FlightRequest;
  /** False while the briefing is stale: saving would store unbriefed inputs. */
  canSave: boolean;
  savedRoutes: SavedRouteSummary[];
  refreshSavedRoutes: () => Promise<void>;
  /** Make a loaded saved flight the current one and brief it. */
  onLoadFlight: (f: FlightRequest) => Promise<void>;
}

/** Sidebar block: saved routes for signed-in users, a sign-in hint otherwise. */
export default function SavedRoutesPanel({
  user, flight, canSave, savedRoutes, refreshSavedRoutes, onLoadFlight,
}: Readonly<Props>) {
  const { t } = useT();
  const [saveRouteName, setSaveRouteName] = useState("");

  if (!user) {
    return (
      <p className="mt-3 border-t border-[var(--line)] pt-3 text-[10px] text-[var(--muted)]">
        <a href="/login" className="text-[var(--accent)] hover:underline">{t("sign_in")}</a>{" "}
        {t("sign_in_to_save")}
      </p>
    );
  }

  return (
    <div className="mt-3 flex flex-col gap-2 border-t border-[var(--line)] pt-3">
      <p className="text-[10px] font-semibold uppercase tracking-wide text-[var(--muted)]">{t("saved_routes")}</p>
      <div className="flex gap-1">
        <input
          type="text"
          placeholder={t("route_name_placeholder")}
          value={saveRouteName}
          onChange={(e) => setSaveRouteName(e.target.value)}
          className="min-w-0 flex-1 rounded-lg border border-[var(--line)] bg-[var(--bg)] px-2 py-1.5 text-[11px] outline-none focus:ring-1 focus:ring-[var(--accent)]/40"
        />
        <button
          disabled={!canSave || !saveRouteName.trim()}
          onClick={async () => {
            if (!canSave || !saveRouteName.trim()) return;
            try {
              await saveRoute(saveRouteName.trim(), { ...flight, notam_confirmed_at: null });
              setSaveRouteName("");
              await refreshSavedRoutes();
            } catch (e) {
              alert(e instanceof Error ? e.message : "Save failed");
            }
          }}
          className="rounded-lg bg-[var(--accent)] px-2 py-1.5 text-[11px] font-bold text-white disabled:opacity-40"
          title={t("save")}
        >
          {t("save")}
        </button>
      </div>
      {savedRoutes.length > 0 && (
        <ul className="space-y-1">
          {savedRoutes.map((r) => (
            <li key={r.id} className="flex items-center gap-1">
              <button
                onClick={async () => {
                  try {
                    const loaded = await getSavedRoute(r.id);
                    await onLoadFlight({ ...loaded.flight, notam_confirmed_at: null });
                  } catch (e) {
                    alert(e instanceof Error ? e.message : "Load failed");
                  }
                }}
                className="min-w-0 flex-1 truncate rounded-lg px-2 py-1 text-left text-[11px] text-[var(--ink)] hover:bg-[var(--panel-2)]"
                title={r.name}
              >
                {r.name}
              </button>
              <button
                onClick={async () => {
                  if (!confirm(`Delete "${r.name}"?`)) return;
                  try {
                    await deleteSavedRoute(r.id);
                    await refreshSavedRoutes();
                  } catch { /* ignore */ }
                }}
                className="shrink-0 rounded px-1 py-0.5 text-[10px] text-[var(--muted)] hover:text-red-500"
                title="Delete"
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}
      {savedRoutes.length === 0 && (
        <p className="text-[10px] text-[var(--muted)]">{t("no_saved_routes")}</p>
      )}
    </div>
  );
}
