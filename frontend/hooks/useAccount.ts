"use client";

import { useCallback, useEffect, useState } from "react";
import { authMe, listSavedRoutes } from "@/lib/api";
import { clearUser, getStoredUser, type AuthUser } from "@/lib/auth";
import type { SavedRouteSummary } from "@/lib/types";

/** Signed-in user (hydrated from storage after mount) and their saved routes. */
export function useAccount() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [savedRoutes, setSavedRoutes] = useState<SavedRouteSummary[]>([]);
  const [isAdmin, setIsAdmin] = useState(false);

  useEffect(() => {
    const stored = getStoredUser();
    setUser(stored);
    // Admin status is decided by the server (column or ADMIN_EMAILS), never cached.
    if (stored) authMe().then((me) => setIsAdmin(me.is_admin)).catch(() => setIsAdmin(false));
  }, []);

  const refreshSavedRoutes = useCallback(async () => {
    // Saved routes need an account; skip the request (and its 401) when logged out.
    if (!getStoredUser()) { setSavedRoutes([]); return; }
    try { setSavedRoutes(await listSavedRoutes()); } catch { /* token expired / revoked */ }
  }, []);

  const signOut = useCallback(() => {
    clearUser();
    setUser(null);
    setSavedRoutes([]);
    setIsAdmin(false);
  }, []);

  return { user, isAdmin, savedRoutes, refreshSavedRoutes, signOut };
}
