"use client";

import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { authLogin, authRegister } from "@/lib/api";
import { storeUser } from "@/lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res =
        mode === "login"
          ? await authLogin(email, password)
          : await authRegister(email, password);
      storeUser({ id: res.user_id, email: res.email, access_token: res.access_token });
      router.push("/");
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setLoading(false);
    }
  }

  let submitLabel = "Create account";
  if (loading) submitLabel = "…";
  else if (mode === "login") submitLabel = "Sign in";

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg)] p-4">
      <div className="w-full max-w-sm space-y-6">
        <div className="space-y-1 text-center">
          <h1 className="text-2xl font-bold tracking-tight text-[var(--ink)]">myEasyVFR</h1>
          <p className="text-sm text-[var(--muted)]">
            {mode === "login" ? "Sign in to your account" : "Create a new account"}
          </p>
        </div>

        <form onSubmit={submit} className="space-y-4 rounded-2xl bg-[var(--panel)] p-6 shadow-sm ring-1 ring-[var(--line)]">
          <div className="space-y-1">
            <label htmlFor="login-email" className="block text-xs font-medium text-[var(--muted)] uppercase tracking-wide">
              Email
            </label>
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-lg border border-[var(--line)] bg-[var(--bg)] px-3 py-2 text-sm text-[var(--ink)] outline-none focus:ring-2 focus:ring-[var(--accent)]/40"
            />
          </div>

          <div className="space-y-1">
            <label htmlFor="login-password" className="block text-xs font-medium text-[var(--muted)] uppercase tracking-wide">
              Password {mode === "register" && <span className="normal-case font-normal">(min 8 chars)</span>}
            </label>
            <input
              id="login-password"
              type="password"
              required
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg border border-[var(--line)] bg-[var(--bg)] px-3 py-2 text-sm text-[var(--ink)] outline-none focus:ring-2 focus:ring-[var(--accent)]/40"
            />
          </div>

          {error && (
            <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600 ring-1 ring-red-200">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-xl bg-[var(--accent)] py-2.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-60"
          >
            {submitLabel}
          </button>
        </form>

        <p className="text-center text-xs text-[var(--muted)]">
          {mode === "login" ? "No account? " : "Already registered? "}
          <button
            onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}
            className="font-medium text-[var(--accent)] hover:underline"
          >
            {mode === "login" ? "Register" : "Sign in"}
          </button>
        </p>

        <p className="text-center text-xs text-[var(--muted)]">
          <Link href="/" className="hover:underline">← Continue without account</Link>
        </p>
      </div>
    </div>
  );
}
