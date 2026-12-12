"use client";

import { useEffect, useState } from "react";
import { getTheme, setTheme as persistTheme, type Theme } from "@/lib/theme";

/** Day/night theme toggle. The actual theme is applied pre-paint by the init
 *  script in layout.tsx; this just reflects and flips it after hydration. */
export default function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("dark");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setTheme(getTheme());
    setMounted(true);
  }, []);

  function toggle() {
    const next: Theme = theme === "dark" ? "light" : "dark";
    persistTheme(next);
    setTheme(next);
  }

  const isDark = theme === "dark";
  const switchLabel = `Switch to ${isDark ? "day" : "night"} theme`;
  // Render a stable label until mounted to avoid a hydration mismatch.
  const label = mounted ? switchLabel : "Toggle theme";
  let icon = "🌓";
  if (mounted) icon = isDark ? "☀️" : "🌙";
  return (
    <button
      onClick={toggle}
      aria-label={label}
      title={label}
      className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[14px] leading-none text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)]"
    >
      {icon}
    </button>
  );
}
