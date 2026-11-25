// ABOUTME(en): Verifies that report creation follows access and pending state.
import { describe, expect, it } from "vitest";

import { zhHans } from "./i18n/zh-Hans";
import { reportCreateAvailability } from "./report-create-availability";

const ready = { creating: false, accountLoading: false, canCreateReport: true } as const;

describe("reportCreateAvailability", () => {
  it("已授权时可新建", () => {
    expect(reportCreateAvailability(ready, zhHans)).toEqual({ disabled: false, reason: "" });
  });

  it("加载账户时等待账户权限", () => {
    expect(reportCreateAvailability({ ...ready, accountLoading: true, canCreateReport: undefined }, zhHans))
      .toEqual({ disabled: true, reason: zhHans.reportList.accountLoading });
  });

  it("账户无创建许可时给出原因", () => {
    expect(reportCreateAvailability({ ...ready, canCreateReport: false }, zhHans))
      .toEqual({ disabled: true, reason: zhHans.reportList.createBlockedNoPermission });
  });
});
