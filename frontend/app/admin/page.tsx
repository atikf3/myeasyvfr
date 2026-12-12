"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import DocumentEditor from "@/components/admin/DocumentEditor";
import DocumentList from "@/components/admin/DocumentList";
import LanguageSwitcher from "@/components/LanguageSwitcher";
import ThemeToggle from "@/components/ThemeToggle";
import { authMe } from "@/lib/api";
import { downloadExport, listAdminDocs, type AdminDoc } from "@/lib/adminApi";
import { getStoredUser } from "@/lib/auth";
import { LocaleProvider, useT } from "@/lib/i18n";

export default function AdminPage() {
  return (
    <LocaleProvider>
      <AdminInner />
    </LocaleProvider>
  );
}

type Gate = "checking" | "admin" | "denied";

function AdminInner() {
  const { t } = useT();
  const [gate, setGate] = useState<Gate>("checking");
  const [signedIn, setSignedIn] = useState(false);
  const [docs, setDocs] = useState<AdminDoc[]>([]);
  const [selected, setSelected] = useState<{ kind: string; key: string } | null>(null);
  const [draft, setDraft] = useState<string | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setDocs(await listAdminDocs());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    const user = getStoredUser();
    setSignedIn(!!user);
    if (!user) { setGate("denied"); return; }
    // The server decides (column or ADMIN_EMAILS); the page never trusts local state.
    authMe()
      .then((me) => { setGate(me.is_admin ? "admin" : "denied"); if (me.is_admin) refresh(); })
      .catch(() => setGate("denied"));
  }, [refresh]);

  function select(kind: string, key: string) {
    setDraft(undefined);
    setSelected({ kind, key });
  }

  function createClub(icao: string) {
    setDraft(`club:\n  name: ""\n  icao_home: "${icao}"\n`);
    setSelected({ kind: "club", key: icao });
  }

  return (
    <main className="mx-auto max-w-[1400px] px-4 py-6 sm:px-8">
      <header className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <Link href="/" className="text-[12px] text-[var(--muted)] hover:text-[var(--ink)]">
            {t("admin_back")}
          </Link>
          <h1 className="text-2xl font-black tracking-tight">
            my<span className="text-[var(--accent)]">Easy</span>VFR · {t("admin_title")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <LanguageSwitcher />
          <ThemeToggle />
        </div>
      </header>

      {gate === "checking" && <p className="text-[13px] text-[var(--muted)]">{t("admin_loading")}</p>}

      {gate === "denied" && (
        <section className="rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-6">
          <h2 className="text-lg font-bold">{t("admin_only")}</h2>
          <p className="mt-1 text-[13px] text-[var(--muted)]">
            {t(signedIn ? "admin_only_hint_signed_in" : "admin_only_hint")}
          </p>
          {!signedIn && (
            <a href="/login" className="mt-3 inline-block text-[13px] font-medium text-[var(--accent)] hover:underline">
              {t("sign_in")}
            </a>
          )}
        </section>
      )}

      {gate === "admin" && (
        <>
          <p className="mb-5 rounded-xl border border-[var(--caution)]/50 bg-[var(--caution)]/10 px-4 py-3 text-[13px] font-medium">
            {t("admin_safety")}
          </p>
          {error && (
            <p role="alert" className="mb-4 rounded-lg bg-[var(--nogo)]/10 px-3 py-2 text-[12px] text-[var(--nogo)]">
              {error}
            </p>
          )}
          <div className="grid gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
            <DocumentList
              docs={docs} selected={selected} onSelect={select} onCreateClub={createClub}
              onExport={() => downloadExport().catch((e) => setError(String(e)))}
            />
            {selected ? (
              <DocumentEditor
                kind={selected.kind} keyName={selected.key} draftYaml={draft} onChanged={refresh}
              />
            ) : (
              <section className="rounded-2xl border border-dashed border-[var(--line)] p-8 text-[13px] text-[var(--muted)]">
                {t("admin_select_hint")}
              </section>
            )}
          </div>
        </>
      )}
    </main>
  );
}
