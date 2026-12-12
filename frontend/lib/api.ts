import type {
  AircraftProfileDetail,
  AircraftProfileSummary,
  Briefing,
  FlightRequest,
  ImportedRoute,
  MinimaProfileDetail,
  MinimaProfileSummary,
  SavedRouteSummary,
} from "./types";
import { authHeaders } from "./auth";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8001";

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      /* ignore */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

export async function getDemoBriefing(): Promise<Briefing> {
  return json<Briefing>(await fetch(`${API_BASE}/briefing/demo`, { cache: "no-store" }));
}

export async function postBriefing(
  flight: FlightRequest,
  refresh = false,
): Promise<Briefing> {
  return json<Briefing>(
    await fetch(`${API_BASE}/briefing${refresh ? "?refresh=true" : ""}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(flight),
      cache: "no-store",
    }),
  );
}

export async function importRoute(file: File): Promise<ImportedRoute> {
  const body = new FormData();
  body.append("file", file);
  return json<ImportedRoute>(
    await fetch(`${API_BASE}/route/import`, { method: "POST", body, cache: "no-store" }),
  );
}

export async function getAircraftProfiles(): Promise<AircraftProfileSummary[]> {
  return json<AircraftProfileSummary[]>(
    await fetch(`${API_BASE}/profiles/aircraft`, { cache: "no-store" }),
  );
}

export async function getAircraftProfileDetail(
  id: string,
): Promise<AircraftProfileDetail> {
  return json<AircraftProfileDetail>(
    await fetch(`${API_BASE}/profiles/aircraft/${encodeURIComponent(id)}`, {
      cache: "no-store",
    }),
  );
}

export async function getMinimaProfiles(): Promise<MinimaProfileSummary[]> {
  return json<MinimaProfileSummary[]>(
    await fetch(`${API_BASE}/profiles/minima`, { cache: "no-store" }),
  );
}

export async function getMinimaProfileDetail(
  id: string,
): Promise<MinimaProfileDetail> {
  return json<MinimaProfileDetail>(
    await fetch(`${API_BASE}/profiles/minima/${encodeURIComponent(id)}`, {
      cache: "no-store",
    }),
  );
}

export const htmlBriefingUrl = `${API_BASE}/briefing.html`;
export const pdfBriefingUrl = `${API_BASE}/briefing.pdf`;

// ── Auth ──────────────────────────────────────────────────────────────────────

interface TokenResponse {
  access_token: string;
  token_type: string;
  user_id: string;
  email: string;
}

export async function authRegister(
  email: string,
  password: string,
): Promise<TokenResponse> {
  return json<TokenResponse>(
    await fetch(`${API_BASE}/auth/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    }),
  );
}

export async function authLogin(
  email: string,
  password: string,
): Promise<TokenResponse> {
  return json<TokenResponse>(
    await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    }),
  );
}

export async function authMe(): Promise<{ id: string; email: string; is_admin: boolean }> {
  return json(
    await fetch(`${API_BASE}/auth/me`, {
      headers: authHeaders(),
      cache: "no-store",
    }),
  );
}

// ── Saved routes ──────────────────────────────────────────────────────────────

export async function listSavedRoutes(): Promise<SavedRouteSummary[]> {
  return json<SavedRouteSummary[]>(
    await fetch(`${API_BASE}/routes`, {
      headers: authHeaders(),
      cache: "no-store",
    }),
  );
}

export async function getSavedRoute(id: string): Promise<{ id: string; name: string; flight: FlightRequest }> {
  return json(
    await fetch(`${API_BASE}/routes/${encodeURIComponent(id)}`, {
      headers: authHeaders(),
      cache: "no-store",
    }),
  );
}

export async function saveRoute(name: string, flight: FlightRequest): Promise<{ id: string; name: string }> {
  return json(
    await fetch(`${API_BASE}/routes`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ name, flight }),
    }),
  );
}

export async function deleteSavedRoute(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/routes/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  if (!res.ok && res.status !== 204) await json(res); // trigger error
}

// ── Profile fork/create ───────────────────────────────────────────────────────

export async function forkAircraftProfile(profileId: string): Promise<{ id: string; forked_from: string }> {
  return json(
    await fetch(`${API_BASE}/profiles/aircraft/${encodeURIComponent(profileId)}/fork`, {
      method: "POST",
      headers: authHeaders(),
    }),
  );
}

export async function getAircraftProfilesAuthed(): Promise<AircraftProfileSummary[]> {
  return json<AircraftProfileSummary[]>(
    await fetch(`${API_BASE}/profiles/aircraft`, {
      headers: authHeaders(),
      cache: "no-store",
    }),
  );
}
