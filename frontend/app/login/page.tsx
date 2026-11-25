"use client";
// ABOUTME(en): Presents the local launcher gate and actionable session recovery instructions.
import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { AccountAccessFrame } from "@/components/auth/account-access-frame";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useAuth } from "@/lib/auth-context";
import { useT } from "@/lib/i18n/locale-context";

export default function LoginPage() {
  const router = useRouter();
  const { session, loading, authError } = useAuth();
  const t = useT();

  useEffect(() => {
    if (session) router.replace("/");
  }, [router, session]);

  return (
    <AccountAccessFrame screenId="login" title={t.localSession.heading}>
      {loading || session ? (
        <p role="status" className="text-sm text-[color:var(--muted-foreground)]">{t.localSession.opening}</p>
      ) : authError ? (
        <InlineAlert variant="error">
          {authError === "expired" ? t.localSession.launchInvalid : t.localSession.unavailable}
        </InlineAlert>
      ) : (
        <p className="text-sm text-[color:var(--muted-foreground)]">{t.localSession.launchRequired}</p>
      )}
    </AccountAccessFrame>
  );
}
