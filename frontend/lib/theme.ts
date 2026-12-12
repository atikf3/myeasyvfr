export type Theme = "light" | "dark";

const KEY = "theme";

/** Current theme from the <html data-theme> attribute set by the init script. */
export function getTheme(): Theme {
  if (typeof document === "undefined") return "dark";
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

/** Persist and apply a theme immediately. */
export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* private mode / storage disabled — in-memory only */
  }
}
