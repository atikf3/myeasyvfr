"use client";

import { useEffect } from "react";

// Opt-in browser error tracking. NEXT_PUBLIC_SENTRY_DSN is inlined at build time
// (the literal property access is required for that). When it is unset the
// effect returns before the dynamic import, so the SDK is never fetched.
const DSN = process.env.NEXT_PUBLIC_SENTRY_DSN?.trim();

export default function Observability() {
  useEffect(() => {
    if (!DSN) return;
    let cancelled = false;

    void import("@sentry/browser").then((Sentry) => {
      if (cancelled) return;
      Sentry.init({
        dsn: DSN,
        environment: process.env.NODE_ENV,
        // v11 replaced sendDefaultPii with dataCollection: no user identity,
        // cookies, HTTP headers or bodies are collected automatically.
        dataCollection: {
          userInfo: false,
          cookies: false,
          httpHeaders: false,
          httpBodies: [],
        },
        tracesSampleRate: 0,
        // No session replay: the Replay integration is not loaded.
        beforeSend(event) {
          if (event.user) {
            delete event.user.email;
            delete event.user.ip_address;
          }
          if (event.request) {
            delete event.request.cookies;
            if (event.request.headers) {
              delete event.request.headers.Authorization;
              delete event.request.headers.Cookie;
            }
          }
          return event;
        },
      });
    });

    return () => {
      cancelled = true;
    };
  }, []);

  return null;
}
