"use client";

import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";

import {
  AUTH_EXPIRED_EVENT,
  ApiError,
  getSessionRequest,
  loginRequest,
  logoutRequest,
  recordSessionActivityRequest,
  refreshSessionRequest,
  SessionData,
} from "@/lib/client-api";
import { sessionTokenTiming } from "@/lib/session-timing";

type SessionContextValue = {
  ready: boolean;
  session: SessionData | null;
  signIn: (email: string, password: string, mfaCode?: string) => Promise<SessionData>;
  signOut: () => Promise<void>;
};

const SessionContext = createContext<SessionContextValue | undefined>(undefined);
const ACTIVITY_INTERVAL_MS = 120_000;
const RETRY_INTERVAL_MS = 15_000;
const EXPIRY_TOLERANCE_MS = 5_000;
type SessionTiming = ReturnType<typeof sessionTokenTiming> & { observedAt: number };

async function withSessionLock<T>(operation: () => Promise<T>): Promise<T> {
  // Browsers that support Web Locks can coordinate cookie rotation across tabs.
  return navigator.locks
    ? navigator.locks.request("breachsim-session-operation", operation)
    : operation();
}

function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [session, setSession] = useState<SessionData | null>(null);
  const [timing, setTiming] = useState<SessionTiming | null>(null);
  const authGeneration = useRef(0);
  const lastActivityRequest = useRef(0);
  const lastInteraction = useRef(0);
  const renewal = useRef<Promise<SessionData | null> | null>(null);

  const applySession = useCallback((next: SessionData | null) => {
    if (!next) {
      setTiming(null);
      setSession(null);
      return;
    }
    const { access_token_expires_in_seconds, ...sessionView } = next;
    const observedAt = Date.now();
    setTiming({ observedAt, ...sessionTokenTiming(access_token_expires_in_seconds, observedAt) });
    // Keep the view stable when only the credentials rotated. Consumers load data
    // on session changes and could otherwise temporarily unmount a form.
    setSession((current) => (
      current?.token_type === sessionView.token_type
      && JSON.stringify(current.user) === JSON.stringify(sessionView.user)
        ? current
        : sessionView
    ));
  }, []);

  useEffect(() => {
    let cancelled = false;
    const generation = authGeneration.current;
    // The API restores the session from an HttpOnly cookie. Browser storage never
    // holds a bearer token.
    void getSessionRequest(false)
      .then((restored) => {
        if (!cancelled && authGeneration.current === generation) applySession(restored);
      })
      .catch(() => {
        if (!cancelled && authGeneration.current === generation) applySession(null);
      })
      .finally(() => {
        if (!cancelled) setReady(true);
      });
    return () => { cancelled = true; };
  }, [applySession]);

  const signedIn = Boolean(session);
  useEffect(() => {
    if (!signedIn) return;
    let checking = false;
    let cancelled = false;
    function checkExpiredSession() {
      if (checking) return;
      checking = true;
      const generation = authGeneration.current;
      // Another tab may have renewed the cookie while this request was in flight.
      // Confirm the current cookie quietly. Never replay the failed action.
      void withSessionLock(async () => (
        !cancelled && authGeneration.current === generation ? getSessionRequest(false) : null
      ))
        .then((current) => {
          if (current && !cancelled && authGeneration.current === generation) applySession(current);
        })
        .catch((error: unknown) => {
          if (isUnauthorized(error) && !cancelled && authGeneration.current === generation) {
            authGeneration.current += 1;
            applySession(null);
          }
        })
        .finally(() => { checking = false; });
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, checkExpiredSession);
    return () => {
      cancelled = true;
      window.removeEventListener(AUTH_EXPIRED_EVENT, checkExpiredSession);
    };
  }, [applySession, signedIn]);

  async function signIn(email: string, password: string, mfaCode?: string) {
    const generation = ++authGeneration.current;
    await renewal.current?.catch(() => null);
    const nextSession = await withSessionLock(() => loginRequest(email, password, mfaCode));
    if (authGeneration.current === generation) {
      lastActivityRequest.current = Date.now();
      lastInteraction.current = 0;
      applySession(nextSession);
    }
    return nextSession;
  }

  async function signOut() {
    const hadSession = Boolean(session);
    authGeneration.current += 1;
    applySession(null);
    if (hadSession) {
      try {
        await renewal.current?.catch(() => null);
        await withSessionLock(() => logoutRequest(""));
      } catch {
        // Keep local state signed out if the server is temporarily unreachable.
      }
    }
  }

  useEffect(() => {
    const userId = session?.user.id;
    if (!userId || !timing) return;
    const generation = authGeneration.current;
    const { observedAt, renewAt, expiresAt } = timing;
    let cancelled = false;
    let timer: number;
    let retryAt = 0;
    let activityRequest: Promise<void> | null = null;

    function isCurrent() {
      return !cancelled && authGeneration.current === generation;
    }

    function schedule(at: number) {
      window.clearTimeout(timer);
      timer = window.setTimeout(checkRenewal, Math.max(0, at - Date.now()));
    }

    function checkRenewal() {
      const now = Date.now();
      if (
        !isCurrent() || renewal.current || document.visibilityState !== "visible"
        || lastInteraction.current < observedAt || now < Math.max(renewAt, retryAt)
      ) return;
      const operation = withSessionLock(async () => {
        await activityRequest;
        if (!isCurrent()) return null;
        const current = await getSessionRequest(false);
        if (!isCurrent()) return null;
        if (current.user.id !== userId) return current;
        const remaining = current.access_token_expires_in_seconds;
        if (remaining != null && Date.now() + remaining * 1000 > expiresAt + EXPIRY_TOLERANCE_MS) {
          return current;
        }
        try {
          return await refreshSessionRequest();
        } catch (error) {
          // Older browsers may rotate concurrently without the cross-tab lock.
          if (isUnauthorized(error)) return getSessionRequest(false);
          throw error;
        }
      });
      renewal.current = operation;
      void operation.then((current) => {
        if (current && isCurrent()) applySession(current);
      }).catch((error: unknown) => {
        if (!isCurrent()) return;
        if (isUnauthorized(error)) {
          authGeneration.current += 1;
          applySession(null);
          return;
        }
        // Retry before expiry where possible, or let the next interaction recheck.
        retryAt = Date.now() + RETRY_INTERVAL_MS;
        if (retryAt < expiresAt) schedule(retryAt);
      }).finally(() => {
        if (renewal.current === operation) renewal.current = null;
      });
    }

    function observeInteraction(event: Event) {
      if (!isCurrent() || !event.isTrusted || document.visibilityState !== "visible") return;
      const now = Date.now();
      lastInteraction.current = now;
      if (!renewal.current && !activityRequest && now - lastActivityRequest.current >= ACTIVITY_INTERVAL_MS) {
        lastActivityRequest.current = now;
        activityRequest = recordSessionActivityRequest().catch((error: unknown) => {
          if (isCurrent() && isUnauthorized(error)) window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
        }).finally(() => { activityRequest = null; });
      }
      checkRenewal();
    }

    schedule(renewAt);
    const inputEvents = ["pointerdown", "keydown", "wheel"] as const;
    for (const name of inputEvents) window.addEventListener(name, observeInteraction, { capture: true, passive: true });
    document.addEventListener("visibilitychange", checkRenewal);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      for (const name of inputEvents) window.removeEventListener(name, observeInteraction, true);
      document.removeEventListener("visibilitychange", checkRenewal);
    };
  }, [applySession, session?.user.id, timing]);

  return <SessionContext.Provider value={{ ready, session, signIn, signOut }}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const context = useContext(SessionContext);
  if (!context) {
    throw new Error("useSession must be used within SessionProvider");
  }
  return context;
}
