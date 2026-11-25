// ABOUTME: 当前产品 Account 与服务端能力投影上下文，所有界面能力均从 GET /api/account 派生。
// ABOUTME: 会话变化时重新读取；上下文只做界面投影，后端仍对每个业务端点执行权威授权。
"use client";

import { createContext, useCallback, useContext, useMemo, useState } from "react";

import { fetchCurrentAccount, type AccountSnapshot } from "./account";
import { useAuth } from "./auth-context";

interface AccountContextValue {
  snapshot: AccountSnapshot | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<AccountSnapshot | null>;
}

const AccountContext = createContext<AccountContextValue>({
  snapshot: null,
  loading: false,
  error: null,
  refresh: async () => null,
});

export function AccountProvider({ children }: { children: React.ReactNode }) {
  const { session } = useAuth();
  const [refreshed, setRefreshed] = useState<{
    session: AccountSnapshot;
    snapshot: AccountSnapshot | null;
    error: string | null;
    loading: boolean;
  } | null>(null);
  const current = refreshed?.session === session ? refreshed : null;
  const snapshot = current ? current.snapshot : session;
  const error = current?.error ?? null;
  const loading = current?.loading ?? false;

  const refresh = useCallback(async () => {
    if (!session) return null;
    setRefreshed((previous) => ({
      session,
      snapshot: previous?.session === session ? previous.snapshot : session,
      error: null,
      loading: true,
    }));
    try {
      const next = await fetchCurrentAccount();
      setRefreshed({ session, snapshot: next, error: null, loading: false });
      return next;
    } catch (cause) {
      setRefreshed({
        session,
        snapshot: null,
        error: cause instanceof Error ? cause.message : "账户信息加载失败",
        loading: false,
      });
      return null;
    }
  }, [session]);

  const value = useMemo(
    () => ({ snapshot, loading, error, refresh }),
    [snapshot, loading, error, refresh],
  );
  return <AccountContext.Provider value={value}>{children}</AccountContext.Provider>;
}

export function useAccount(): AccountContextValue {
  return useContext(AccountContext);
}
