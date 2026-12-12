"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AdminApiError, getAdminDoc, getAudit, resetAdminDoc, saveAdminDoc, unverifyAdminDoc,
  verifyAdminDoc, type AdminDocDetail, type AuditEntry,
} from "@/lib/adminApi";
import { useT } from "@/lib/i18n";
import { inputCls, labelCls } from "@/components/ui";
import { VerifiedBadge, fmtStamp } from "./DocumentList";

interface Props {
  kind: string;
  keyName: string;
  /** Starting text for a document that has no file yet (a new club). */
  draftYaml?: string;
  onChanged: () => void;
}

type Confirm = "reset" | "verify" | "unverify" | null;
type Problem = { status: number; message: string } | null;

const btn =
  "rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)] disabled:opacity-40";

export default function DocumentEditor({ kind, keyName, draftYaml, onChanged }: Readonly<Props>) {
  const { t } = useT();
  const [detail, setDetail] = useState<AdminDocDetail | null>(null);
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [showFile, setShowFile] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [verifySource, setVerifySource] = useState("");
  const [history, setHistory] = useState<AuditEntry[]>([]);

  const loadHistory = useCallback(
    () => getAudit(kind, keyName).then(setHistory).catch(() => setHistory([])),
    [kind, keyName],
  );

  const load = useCallback(async () => {
    setProblem(null);
    setConfirm(null);
    try {
      const d = await getAdminDoc(kind, keyName);
      setDetail(d);
      setText(d.yaml);
    } catch (e) {
      if (draftYaml !== undefined && e instanceof AdminApiError && e.status === 404) {
        // New club: nothing stored yet, start from the skeleton.
        setDetail({
          kind: "club", key: keyName, label: keyName, source: "override", has_file: false,
          revision: 0, verified: null, verified_by: null, verified_at: null,
          verified_source: null, updated_by: null, updated_at: null,
          yaml: draftYaml, file_yaml: null,
        });
        setText(draftYaml);
      } else {
        setProblem({ status: e instanceof AdminApiError ? e.status : 0, message: String(e) });
      }
    }
    loadHistory();
  }, [kind, keyName, draftYaml, loadHistory]);

  useEffect(() => {
    setNote("");
    setNotice(null);
    setShowFile(false);
    setDetail(null);
    load();
  }, [load]);

  async function run(action: () => Promise<AdminDocDetail | { deleted: true }>, okMsg: string) {
    setBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      const res = await action();
      if ("deleted" in res) {
        setNotice(okMsg);
        setDetail(null);
        setText("");
      } else {
        setDetail(res);
        setText(res.yaml);
        setNotice(okMsg.replace("{rev}", String(res.revision)));
      }
      setConfirm(null);
      setNote("");
      setVerifySource("");
      onChanged();
      loadHistory();
    } catch (e) {
      const status = e instanceof AdminApiError ? e.status : 0;
      setProblem({ status, message: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }

  if (!detail) {
    return (
      <section className="rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-5 text-[13px] text-[var(--muted)]">
        {problem ? <ProblemBox problem={problem} /> : notice ?? t("admin_loading")}
      </section>
    );
  }

  const rev = detail.revision;
  const dirty = text !== detail.yaml;
  const isAircraft = kind === "aircraft";
  const canSave = !busy && text.trim() !== "" && note.trim() !== "";

  return (
    <section className="space-y-4 rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-[10px] font-bold uppercase tracking-wide text-[var(--muted)]">
            {t(`admin_kind_${kind}`)} · {t("admin_revision", { rev: String(rev) })}
          </div>
          <h2 className="text-lg font-bold">{detail.label}</h2>
          <div className="font-mono text-[11px] text-[var(--muted)]">{detail.key}</div>
        </div>
        <VerifiedBadge doc={detail} />
      </header>

      {isAircraft && detail.verified && detail.verified_source && (
        <p className="rounded-lg bg-[var(--ok)]/10 px-3 py-2 text-[12px] text-[var(--ok)]">
          {t("admin_verified_against", { source: detail.verified_source })}
        </p>
      )}

      <div className={showFile && detail.file_yaml ? "grid gap-4 lg:grid-cols-2" : ""}>
        <div>
          <label className={labelCls} htmlFor="admin-yaml">{t("admin_editor_yaml")}</label>
          <textarea
            id="admin-yaml"
            value={text}
            onChange={(e) => setText(e.target.value)}
            spellCheck={false}
            rows={24}
            className={`${inputCls} font-mono text-[12px] leading-relaxed`}
            style={{ whiteSpace: "pre", overflowX: "auto" }}
          />
        </div>
        {showFile && detail.file_yaml && (
          <div>
            <label className={labelCls}>{t("admin_file_version")}</label>
            <textarea
              readOnly
              value={detail.file_yaml}
              rows={24}
              className={`${inputCls} font-mono text-[12px] leading-relaxed opacity-80`}
              style={{ whiteSpace: "pre", overflowX: "auto" }}
            />
          </div>
        )}
      </div>

      {detail.file_yaml && (
        <button className={btn} onClick={() => setShowFile((s) => !s)}>
          {t(showFile ? "admin_hide_file" : "admin_show_file")}
        </button>
      )}

      <div>
        <label className={labelCls} htmlFor="admin-note">{t("admin_note_label")}</label>
        <input
          id="admin-note"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder={t("admin_note_placeholder")}
          className={inputCls}
        />
        <p className="mt-1 text-[10px] text-[var(--muted)]">{t("admin_note_hint")}</p>
      </div>

      {problem && <ProblemBox problem={problem} />}
      {notice && (
        <output className="block rounded-lg bg-[var(--ok)]/10 px-3 py-2 text-[12px] text-[var(--ok)]">
          {notice}
        </output>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          disabled={!canSave}
          onClick={() => run(
            () => saveAdminDoc(kind, keyName, { yaml: text, note, expected_revision: rev }),
            t("admin_saved", { rev: "{rev}" }),
          )}
          className="rounded-lg bg-[var(--accent)] px-4 py-2 text-[13px] font-bold text-white shadow-lg shadow-[var(--accent)]/20 transition hover:brightness-110 disabled:opacity-40"
        >
          {busy ? t("admin_saving") : t("admin_save")}
        </button>
        <button className={btn} disabled={busy || detail.source === "file"}
          onClick={() => setConfirm("reset")}>
          {t("admin_reset")}
        </button>
        {isAircraft && (
          <>
            <button className={btn} disabled={busy || dirty} onClick={() => setConfirm("verify")}>
              {t("admin_verify")}
            </button>
            <button className={btn} disabled={busy || dirty || !detail.verified}
              onClick={() => setConfirm("unverify")}>
              {t("admin_unverify")}
            </button>
          </>
        )}
        <button className={btn} disabled={busy} onClick={load}>{t("admin_reload")}</button>
      </div>
      {isAircraft && dirty && (
        <p className="text-[11px] text-[var(--caution)]">{t("admin_save_before_verify")}</p>
      )}

      {confirm === "reset" && (
        <ConfirmBox title={t("admin_reset")} busy={busy} onCancel={() => setConfirm(null)}
          confirmLabel={t("admin_reset")}
          onConfirm={() => run(
            () => resetAdminDoc(kind, keyName, rev), t("admin_reset_done"))}>
          <p>{t("admin_reset_explain")}</p>
        </ConfirmBox>
      )}

      {confirm === "verify" && (
        <ConfirmBox title={t("admin_verify_title")} busy={busy} onCancel={() => setConfirm(null)}
          confirmLabel={t("admin_verify_confirm")} disabled={verifySource.trim() === ""}
          onConfirm={() => run(
            () => verifyAdminDoc(kind, keyName, verifySource, rev), t("admin_verified_done"))}>
          <p>{t("admin_verify_explain")}</p>
          <label className={`${labelCls} mt-3`} htmlFor="admin-verify-source">
            {t("admin_verify_source_label")}
          </label>
          <input
            id="admin-verify-source"
            value={verifySource}
            onChange={(e) => setVerifySource(e.target.value)}
            placeholder={t("admin_verify_source_placeholder")}
            className={inputCls}
          />
        </ConfirmBox>
      )}

      {confirm === "unverify" && (
        <ConfirmBox title={t("admin_unverify")} busy={busy} onCancel={() => setConfirm(null)}
          confirmLabel={t("admin_unverify")}
          onConfirm={() => run(
            () => unverifyAdminDoc(kind, keyName, rev), t("admin_unverified_done"))}>
          <p>{t("admin_unverify_explain")}</p>
        </ConfirmBox>
      )}

      <div>
        <h3 className="mb-2 text-[12px] font-bold uppercase tracking-wide">{t("admin_history")}</h3>
        {history.length === 0 ? (
          <p className="text-[12px] text-[var(--muted)]">{t("admin_history_empty")}</p>
        ) : (
          <ul className="divide-y divide-[var(--line)] rounded-xl border border-[var(--line)] bg-[var(--panel-2)]">
            {history.map((h) => (
              <li key={h.id} className="px-3 py-2 text-[12px]">
                <span className="font-bold">{t(`admin_action_${h.action}`)}</span>
                <span className="text-[var(--muted)]"> · {h.actor_email} · {fmtStamp(h.at)}</span>
                {h.note && <div className="mt-0.5 text-[var(--muted)]">{h.note}</div>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function ProblemBox({ problem }: Readonly<{ problem: NonNullable<Problem> }>) {
  const { t } = useT();
  let title: string;
  if (problem.status === 409) title = t("admin_error_409");
  else if (problem.status === 422) title = t("admin_error_422");
  else if (problem.status === 403 || problem.status === 401) title = t("admin_error_auth");
  else title = t("admin_error_other");
  return (
    <div role="alert"
      className="rounded-lg border border-[var(--nogo)]/50 bg-[var(--nogo)]/10 px-3 py-2 text-[12px] text-[var(--nogo)]">
      <div className="font-bold">{title}</div>
      <pre className="mt-1 whitespace-pre-wrap font-sans">{problem.message}</pre>
    </div>
  );
}

function ConfirmBox({
  title, children, onConfirm, onCancel, confirmLabel, busy, disabled,
}: Readonly<{
  title: string;
  children: React.ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
  confirmLabel: string;
  busy: boolean;
  disabled?: boolean;
}>) {
  const { t } = useT();
  return (
    // Inline, non-modal confirmation: an open <dialog> kept in the normal flow.
    <dialog open aria-label={title}
      className="static m-0 w-full max-w-none text-[color:inherit] rounded-xl border border-[var(--caution)]/50 bg-[var(--caution)]/10 p-4 text-[12px]">
      <h3 className="mb-1 text-[13px] font-bold">{title}</h3>
      {children}
      <div className="mt-3 flex gap-2">
        <button onClick={onConfirm} disabled={busy || disabled}
          className="rounded-lg bg-[var(--caution)] px-3 py-2 text-[12px] font-bold text-white transition hover:brightness-110 disabled:opacity-40">
          {confirmLabel}
        </button>
        <button onClick={onCancel} className={btn}>{t("admin_cancel")}</button>
      </div>
    </dialog>
  );
}
