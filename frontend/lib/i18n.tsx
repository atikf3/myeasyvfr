"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import en from "@/messages/en.json";
import fr from "@/messages/fr.json";
import it from "@/messages/it.json";

export type Locale = "en" | "fr" | "it";

const MESSAGES: Record<Locale, Record<string, string>> = { en, fr, it };
const LOCALE_KEY = "myeasyvfr_locale";

interface I18nCtx {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: (key: string, vars?: Record<string, string>) => string;
}

const I18nContext = createContext<I18nCtx>({
  locale: "en",
  setLocale: () => {},
  t: (k) => k,
});

export function LocaleProvider({ children }: Readonly<{ children: React.ReactNode }>) {
  const [locale, setLocale] = useState<Locale>("en");

  useEffect(() => {
    const stored = localStorage.getItem(LOCALE_KEY) as Locale | null;
    if (stored && stored in MESSAGES) setLocale(stored);
  }, []);

  const changeLocale = useCallback((l: Locale) => {
    setLocale(l);
    localStorage.setItem(LOCALE_KEY, l);
  }, []);

  const t = useCallback(
    (key: string, vars?: Record<string, string>) => {
      let msg =
        MESSAGES[locale][key] ?? MESSAGES["en"][key] ?? key;
      if (vars) {
        for (const [k, v] of Object.entries(vars)) {
          msg = msg.replaceAll(`{${k}}`, v);
        }
      }
      return msg;
    },
    [locale],
  );

  const value = useMemo(() => ({ locale, setLocale: changeLocale, t }), [locale, changeLocale, t]);

  return (
    <I18nContext.Provider value={value}>
      {children}
    </I18nContext.Provider>
  );
}

export function useT() {
  return useContext(I18nContext);
}
