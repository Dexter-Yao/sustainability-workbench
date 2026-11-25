// ABOUTME(en): Shares report creation controls between the empty and populated list views.
import type { Dictionary } from "./i18n/dictionary";

export interface ReportCreateAvailabilityInput {
  /** 正在创建中。 */
  creating: boolean;
  /** 账户能力尚未到达。 */
  accountLoading: boolean;
  /** 账户能力投影中的创建许可；未到达时为 undefined。 */
  canCreateReport: boolean | undefined;
}

export interface ReportCreateAvailability {
  disabled: boolean;
  /** 禁用原因；始终给出可行动的说明，不留空按钮。 */
  reason: string;
}

export function reportCreateAvailability(
  input: ReportCreateAvailabilityInput,
  t: Dictionary,
): ReportCreateAvailability {
  if (input.creating) return { disabled: true, reason: t.createReport.creating };
  if (input.accountLoading) return { disabled: true, reason: t.reportList.accountLoading };
  if (input.canCreateReport !== true) {
    return { disabled: true, reason: t.reportList.createBlockedNoPermission };
  }
  return { disabled: false, reason: "" };
}
