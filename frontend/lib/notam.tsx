"use client";

// Manual NOTAM confirmation ("I checked the NOTAMs on SkyBriefing"). The backend only
// honours it when <= 6 h old, so the UI treats anything older as unticked. Persisted in
// localStorage together with the route it was confirmed for.

import { createContext, useContext } from "react";

const KEY = "myeasyvfr.notam";
export const NOTAM_MAX_AGE_MS = 6 * 3600 * 1000;

export interface NotamCtx {
  /** ISO-8601 UTC time of the pilot's confirmation, or null. */
  confirmedAt: string | null;
  /** True when a previous confirmation was dropped because it was > 6 h old. */
  expired: boolean;
  /** Tick (true) / untick (false); regenerates the briefing. */
  setConfirmed: (on: boolean) => void;
}

export const NotamContext = createContext<NotamCtx | null>(null);
export function useNotam(): NotamCtx | null {
  return useContext(NotamContext);
}

export function routeKey(r: {
  departure: string;
  destination: string;
  alternate: string | null;
}): string {
  return [r.departure, r.destination, r.alternate ?? ""].join("|").toUpperCase();
}

export function isFresh(iso: string, now = Date.now()): boolean {
  const t = Date.parse(iso);
  return !Number.isNaN(t) && now - t <= NOTAM_MAX_AGE_MS && t - now < 60_000;
}

export function loadNotam(): { at: string; route: string } | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const v = JSON.parse(raw);
    if (typeof v?.at === "string" && typeof v?.route === "string") return v;
  } catch {
    /* ignore */
  }
  return null;
}

export function saveNotam(at: string, route: string): void {
  try {
    localStorage.setItem(KEY, JSON.stringify({ at, route }));
  } catch {
    /* ignore */
  }
}

export function clearNotam(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}

/** "08:12Z" */
export function formatZ(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}Z`;
}
