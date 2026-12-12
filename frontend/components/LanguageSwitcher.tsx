"use client";

import { useT, type Locale } from "@/lib/i18n";

const LOCALES: { code: Locale; label: string }[] = [
  { code: "en", label: "EN" },
  { code: "fr", label: "FR" },
  { code: "it", label: "IT" },
];

export default function LanguageSwitcher() {
  const { locale, setLocale } = useT();
  return (
    <div className="flex overflow-hidden rounded-lg border border-[var(--line)]">
      {LOCALES.map(({ code, label }) => (
        <button
          key={code}
          onClick={() => setLocale(code)}
          className={`px-3 py-2 text-[12px] font-bold uppercase transition ${
            locale === code
              ? "bg-[var(--accent)] text-white"
              : "bg-[var(--panel)] text-[var(--muted)] hover:text-[var(--ink)]"
          }`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
