// ABOUTME: 页尾生成区的轻量渲染回归——processing 为真时资料行显示处理中、主按钮置灰并给出 §7.1 既有原因；
// ABOUTME: Verifies the disabled reasons for report generation.
// ABOUTME: mock 外部服务边界（app-context/account-context/active-report-scope/material-workspace-api/report-generation-api），组件本体真实渲染。
// @vitest-environment happy-dom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/app-context", () => ({
  useApp: () => ({
    activeReportId: "report-1",
    activeReportCapabilities: { material_agent_enabled: true },
  }),
}));

// scope 与账户快照用可变 holder，用例内按需改写（过期/不可生成等分支）。
const scopeState = vi.hoisted(() => ({
  current: { status: "ready", materialAgentEnabled: true, canGenerate: true },
}));
vi.mock("@/lib/active-report-scope", () => ({
  activeReportScope: () => scopeState.current,
}));

const { fetchReportPreparation, createReportGeneration } = vi.hoisted(() => ({
  fetchReportPreparation: vi.fn(),
  createReportGeneration: vi.fn(),
}));

vi.mock("@/lib/material-workspace-api", () => ({
  fetchReportPreparation,
}));

vi.mock("@/lib/report-generation-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/report-generation-api")>()),
  createReportGeneration,
}));

import { GenerationSection } from "./generation-section";

const preparation = {
  generation_eligible: true,
  generation_blockers: [],
  areas: [],
  report_state_seq: 3,
  assessment_partially_scored: false,
  assessment_scored_topic_count: 0,
  assessment_applicable_topic_count: 0,
  report_update_available: false,
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  scopeState.current = { status: "ready", materialAgentEnabled: true, canGenerate: true };
});

describe("生成权限的禁用原因", () => {
  it("加载时说明正在读取权限", async () => {
    scopeState.current = { ...scopeState.current, status: "loading", canGenerate: false };
    fetchReportPreparation.mockResolvedValue(preparation);
    render(<GenerationSection intake={null} blockedFileCount={0} />);

    const button = (await screen.findByText("生成报告", { selector: "button" })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText("正在读取报告权限…")).toBeTruthy();
    expect(screen.queryByText("当前账户无法生成报告。")).toBeNull();
    expect(screen.queryByText("生成前还需完成必填信息")).toBeNull();
  });

  it("账户无法生成时说明权限限制", async () => {
    scopeState.current = { ...scopeState.current, canGenerate: false };
    fetchReportPreparation.mockResolvedValue(preparation);
    render(<GenerationSection intake={null} blockedFileCount={0} />);

    const button = (await screen.findByText("生成报告", { selector: "button" })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText("当前账户无法生成报告。")).toBeTruthy();
  });
});

describe("生成区的处理中置灰", () => {
  it("processing 为真时按钮 disabled、资料行显示正在处理并给出原因", async () => {
    fetchReportPreparation.mockResolvedValue(preparation);
    render(<GenerationSection intake={null} blockedFileCount={0} processing />);

    const button = (await screen.findByText("生成报告", { selector: "button" })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText("资料正在处理，完成后即可生成。")).toBeTruthy();
    expect(screen.getByText("正在处理")).toBeTruthy();
  });

  it("processing 为假时按钮可点，资料行按快照如实陈述", async () => {
    fetchReportPreparation.mockResolvedValue(preparation);
    render(<GenerationSection intake={null} blockedFileCount={0} />);

    const button = (await screen.findByText("生成报告", { selector: "button" })) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    expect(screen.queryByText("资料正在处理，完成后即可生成。")).toBeNull();
    expect(screen.getByText("无上传资料")).toBeTruthy();
  });
});
