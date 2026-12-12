"use client";

// The user record (including the access token) lives under USER_KEY only.
// LEGACY_TOKEN_KEY was a redundant second copy of the token: it is still read
// as a fallback for sessions stored by older versions and removed on sign-out.
const LEGACY_TOKEN_KEY = "myeasyvfr_token";
const USER_KEY = "myeasyvfr_user";

export interface AuthUser {
  id: string;
  email: string;
  access_token: string;
}

function read(key: string): string | null {
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // storage blocked / private mode
  }
}

export function getStoredUser(): AuthUser | null {
  const raw = read(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthUser;
  } catch {
    return null;
  }
}

export function storeUser(user: AuthUser): void {
  try {
    localStorage.setItem(USER_KEY, JSON.stringify(user));
    localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch {
    /* storage unavailable: the session just won't persist */
  }
}

export function clearUser(): void {
  try {
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch {
    /* nothing to clear */
  }
}

export function getToken(): string | null {
  return getStoredUser()?.access_token ?? read(LEGACY_TOKEN_KEY);
}

export function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}
