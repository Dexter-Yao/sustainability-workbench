"use client";
// ABOUTME(en): Exchanges the launcher's grant and checks this tab's workbench session.
// ABOUTME(en): The backend owns authentication; React state only gates the browser UI.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { fetchCurrentAccount, type AccountSnapshot } from "./account";
import { isSessionExpired } from "./api-error";
import {
  clearLocalSessionProof,
  endLocalSession,
  exchangeLocalLaunchCode,
  localSessionHeaders,
  takeLocalLaunchCode,
} from "./local-session";

type LaunchError = "expired" | "unavailable";

interface AuthContextValue {
  session: AccountSnapshot | null;
  loading: boolean;
  authError: LaunchError | null;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  session: null,
  loading: true,
  authError: null,
  signOut: async () => {},
});

async function openSession(code: string | null): Promise<{ session: AccountSnapshot | null; error: LaunchError | null }> {
  try {
    if (code !== null) {
      const exchanged = await exchangeLocalLaunchCode(code);
      if (exchanged.status === 401) return { session: null, error: "expired" };
      if (exchanged.status !== 204) return { session: null, error: "unavailable" };
    } else if (!Object.keys(localSessionHeaders()).length) {
      return { session: null, error: null };
    }
    return { session: await fetchCurrentAccount(), error: null };
  } catch (error) {
    if (isSessionExpired(error)) {
      clearLocalSessionProof();
      return { session: null, error: "expired" };
    }
    return { session: null, error: "unavailable" };
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<AccountSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState<LaunchError | null>(null);
  const opening = useRef<ReturnType<typeof openSession> | null>(null);

  useEffect(() => {
    let active = true;
    let observed: ReturnType<typeof openSession> | null = null;
    function observe(result: ReturnType<typeof openSession>) {
      observed = result;
      void result.then((next) => {
        if (!active || observed !== result) return;
        setSession(next.session);
        setAuthError(next.error);
        setLoading(false);
      });
    }

    function reopen() {
      const code = takeLocalLaunchCode();
      if (code === null) return;
      setLoading(true);
      opening.current = openSession(code);
      observe(opening.current);
    }

    // Strict Mode may replay the effect. Both observers share the same grant exchange.
    opening.current ??= openSession(takeLocalLaunchCode());
    observe(opening.current);
    window.addEventListener("hashchange", reopen);
    return () => {
      active = false;
      window.removeEventListener("hashchange", reopen);
    };
  }, []);

  const signOut = useCallback(async () => {
    try {
      await endLocalSession();
    } catch {
      // Clearing the tab's proof also ends local access if the process has already stopped.
    } finally {
      clearLocalSessionProof();
      setSession(null);
      setAuthError(null);
    }
  }, []);

  const value = useMemo(
    () => ({ session, loading, authError, signOut }),
    [session, loading, authError, signOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}
