// ABOUTME(en): The local account snapshot, available controls and onboarding state.
import { localApiFetch } from "./local-session";
import { parseErrorResponse } from "./api-error";
import type { ReportCapabilitiesResponse } from "./report-api.generated";

export interface AccountCapabilities extends ReportCapabilitiesResponse {
  can_create_report: boolean;
  can_edit_existing: boolean;
}

export interface AccountSnapshot {
  account: {
    id: string;
    email: string | null;
    organization_name: string | null;
    status: string;
    registered_at: string;
    last_active_at: string | null;
    /** 首次引导 coach mark 的已读步骤集（design.md §6.1）；旧后端缺省时视为空。 */
    onboarding_seen?: string[];
  };
  capabilities: AccountCapabilities;
}

async function accountApiFetch(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await localApiFetch(url, init);
  } catch (cause) {
    throw new Error("无法连接账户服务，请检查网络后重试", { cause });
  }
}

export async function fetchCurrentAccount(): Promise<AccountSnapshot> {
  const res = await accountApiFetch(`/api/account`, {});
  if (!res.ok) throw await parseErrorResponse(res, "账户信息加载失败");
  return (await res.json()) as AccountSnapshot;
}

/** 全量替换首次引导已读步骤；空数组即「重新开启引导」。 */
export async function putOnboardingSeen(steps: string[]): Promise<string[]> {
  const res = await accountApiFetch(`/api/account/onboarding-seen`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ steps }),
  });
  if (!res.ok) throw await parseErrorResponse(res, "引导状态保存失败");
  const payload = (await res.json()) as { onboarding_seen: string[] };
  return payload.onboarding_seen;
}
