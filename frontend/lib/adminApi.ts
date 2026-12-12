import { API_BASE } from "./api";
import { authHeaders } from "./auth";

export type DocKind = "aircraft" | "club" | "links" | "frequencies";

export interface AdminDoc {
  kind: DocKind;
  key: string;
  label: string;
  source: "file" | "override";
  has_file: boolean;
  revision: number;
  /** null for kinds that have no verification (everything but aircraft) */
  verified: boolean | null;
  verified_by: string | null;
  verified_at: string | null;
  verified_source: string | null;
  updated_by: string | null;
  updated_at: string | null;
}

export interface AdminDocDetail extends AdminDoc {
  yaml: string;
  file_yaml: string | null;
}

export interface AuditEntry {
  id: number;
  at: string;
  actor_email: string;
  action: "edit" | "verify" | "unverify" | "reset" | "grant" | "revoke";
  kind: string;
  key: string;
  note: string | null;
}

/** An API error with the HTTP status, so the UI can word 409 / 422 / 403 differently. */
export class AdminApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** FastAPI detail is a string, or Pydantic's list of {loc, msg}. */
export function formatDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((e) => {
        const loc = Array.isArray(e?.loc) ? e.loc.join(".") : "";
        const msg = e?.msg ?? JSON.stringify(e);
        return loc ? `${loc}: ${msg}` : String(msg);
      })
      .join("\n");
  }
  return detail == null ? "" : JSON.stringify(detail);
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}/admin${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...authHeaders(),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = formatDetail((await res.json()).detail) || detail;
    } catch {
      /* not JSON */
    }
    throw new AdminApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const docPath = (kind: string, key: string) =>
  `/documents/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`;

export const listAdminDocs = () => call<AdminDoc[]>("/documents");

export const getAdminDoc = (kind: string, key: string) =>
  call<AdminDocDetail>(docPath(kind, key));

export const saveAdminDoc = (
  kind: string, key: string,
  body: { yaml: string; note: string; expected_revision: number | null },
) => call<AdminDocDetail>(docPath(kind, key), { method: "PUT", body: JSON.stringify(body) });

export const resetAdminDoc = (kind: string, key: string, expected_revision: number | null) =>
  call<AdminDocDetail | { deleted: true }>(`${docPath(kind, key)}/reset`, {
    method: "POST", body: JSON.stringify({ expected_revision }),
  });

export const verifyAdminDoc = (
  kind: string, key: string, source: string, expected_revision: number | null,
) => call<AdminDocDetail>(`${docPath(kind, key)}/verify`, {
  method: "POST", body: JSON.stringify({ source, expected_revision }),
});

export const unverifyAdminDoc = (kind: string, key: string, expected_revision: number | null) =>
  call<AdminDocDetail>(`${docPath(kind, key)}/unverify`, {
    method: "POST", body: JSON.stringify({ expected_revision }),
  });

export const getAudit = (kind: string, key: string, limit = 50) =>
  call<AuditEntry[]>(
    `/audit?kind=${encodeURIComponent(kind)}&key=${encodeURIComponent(key)}&limit=${limit}`,
  );

/** Download every override as a zip (needs the auth header, so not a plain link). */
export async function downloadExport(): Promise<void> {
  const res = await fetch(`${API_BASE}/admin/export`, { headers: authHeaders(), cache: "no-store" });
  if (!res.ok) throw new AdminApiError(res.status, res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = "myeasyvfr-community-data.zip";
  a.click();
  URL.revokeObjectURL(url);
}
