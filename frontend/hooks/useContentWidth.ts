"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// ── content-width persistence ────────────────────────────────────────────────
const CONTENT_W_KEY = "myeasyvfr_content_width";
const CONTENT_MIN = 380;
const CONTENT_MAX = 1800;

function clamp(v: number, lo: number, hi: number) {
  return Math.max(lo, Math.min(hi, v));
}

function readContentWidth(): number | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem(CONTENT_W_KEY);
  if (!raw) return null;
  const n = Number.parseInt(raw, 10);
  return Number.isNaN(n) ? null : clamp(n, CONTENT_MIN, CONTENT_MAX);
}

/**
 * User-resizable content column. `contentWidth` is null (flex-1, fill) until the
 * user drags the handle; the chosen width is persisted in localStorage.
 */
export function useContentWidth() {
  // null = flex-1 (fill all); number = explicit pixel width chosen by user
  const [contentWidth, setContentWidth] = useState<number | null>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const isDragging = useRef(false);
  const dragStartX = useRef(0);
  const dragStartW = useRef(0);

  // hydrate from localStorage after mount
  useEffect(() => {
    setContentWidth(readContentWidth());
  }, []);

  // window-level pointer handlers so dragging outside the handle works
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      if (!isDragging.current) return;
      const delta = e.clientX - dragStartX.current;
      setContentWidth(clamp(dragStartW.current + delta, CONTENT_MIN, CONTENT_MAX));
    };
    const onUp = (e: PointerEvent) => {
      if (!isDragging.current) return;
      isDragging.current = false;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      const final = clamp(dragStartW.current + (e.clientX - dragStartX.current), CONTENT_MIN, CONTENT_MAX);
      localStorage.setItem(CONTENT_W_KEY, String(final));
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, []);

  const startDrag = useCallback((e: React.PointerEvent) => {
    e.preventDefault();
    const w = contentRef.current?.offsetWidth ?? (contentWidth ?? 800);
    isDragging.current = true;
    dragStartX.current = e.clientX;
    dragStartW.current = w;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  }, [contentWidth]);

  const resetWidth = useCallback(() => {
    setContentWidth(null);
    localStorage.removeItem(CONTENT_W_KEY);
  }, []);

  return { contentWidth, contentRef, startDrag, resetWidth };
}
