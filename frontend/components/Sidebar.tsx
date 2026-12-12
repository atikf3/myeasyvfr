"use client";

import type { Flag } from "@/lib/types";
import { flagMeta } from "./flags";

export interface NavItem {
  id: string;
  label: string;
  hint?: string;
  flag?: Flag; // optional status dot derived from the briefing
}

export default function Sidebar({
  items,
  active,
  onSelect,
}: Readonly<{
  items: NavItem[];
  active: string;
  onSelect: (id: string) => void;
}>) {
  return (
    <nav className="flex gap-1 overflow-x-auto lg:flex-col lg:gap-1.5 lg:overflow-visible">
      {items.map((it) => {
        const on = it.id === active;
        return (
          <button
            key={it.id}
            onClick={() => onSelect(it.id)}
            className={`flex shrink-0 items-center gap-2 rounded-xl px-3 py-2 text-left text-[13px] font-medium transition lg:w-full ${
              on
                ? "bg-[var(--accent)]/15 text-[var(--ink)] ring-1 ring-[var(--accent)]/40"
                : "text-[var(--muted)] hover:bg-[var(--panel-2)] hover:text-[var(--ink)]"
            }`}
          >
            {it.flag ? (
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${flagMeta(it.flag).dot}`}
              />
            ) : (
              <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--line)]" />
            )}
            <span className="flex flex-col">
              {it.label}
              {it.hint && (
                <span className="hidden text-[10px] font-normal text-[var(--muted)] lg:block">
                  {it.hint}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </nav>
  );
}
