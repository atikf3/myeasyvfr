"use client";

// Per-item "CHECK" state (Annonce de vol, pilot documents, …). Persisted in
// localStorage so ticks survive reloads, and shared across components via a tiny
// external store so the print/PDF export can read the same set the UI shows.

import { useSyncExternalStore } from "react";

const KEY = "myeasyvfr.checks";

/** Stable key for a checkable row: section title + item label. Mirrors the
 *  backend template (`s.title ~ '::' ~ item.label`). */
export function checkKey(sectionTitle: string, label: string): string {
  return `${sectionTitle}::${label}`;
}

function load(): Set<string> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = localStorage.getItem(KEY);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

let state = load();
const listeners = new Set<() => void>();
const EMPTY = new Set<string>();

export function getChecks(): Set<string> {
  return state;
}

export function toggleCheck(key: string): void {
  const next = new Set(state);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  state = next;
  try {
    localStorage.setItem(KEY, JSON.stringify([...next]));
  } catch {
    /* ignore quota / disabled storage */
  }
  listeners.forEach((l) => l());
}

function subscribe(cb: () => void): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

/** Subscribe a component to the shared check set. */
export function useChecks(): Set<string> {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => EMPTY,
  );
}
