// ABOUTME: 评分页分类图例交互回归：图例为视图级过滤（计数随当前预览散点，完成后与权威值一致），矩阵是前端 SVG 即时预览——
// ABOUTME: 被隐藏分类的散点淡出保位（data-shown=false）而非移除，清单同步过滤，完整结果恢复全显。
// ABOUTME(en): The plot and legend share the four quadrant colors. Filtering only changes the points.
// @vitest-environment happy-dom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/intake/scoring",
}));

vi.mock("@/lib/app-context", () => ({
  useAppOptional: () => null,
  useApp: () => ({
    // 分类名是包资产：真实 useApp() 保证 report 非空（AppProvider 在 report 为空时
    // 直接渲染错误页），此处补齐 assessmentVocabulary 才是真实形态。
    report: {
      sections: [{ blocks: [{ id: "sm.matrix_image", image: { caption: "重要性議題矩陣" } }] }],
      assessmentVocabulary: {
        materiality: { dual: "高度重要", impact: "對持份者重要", financial: "對業務重要", non: "一般關注" },
        materialityAxes: { financial: "對業務的重要性", impact: "對持份者的重要性" },
        iroKind: { impact: "影响", risk: "风险", opportunity: "机遇", risk_opportunity: "风险与机遇" },
        impactClass: { actual_positive: "实际正面影响", potential_positive: "潜在正面影响", potential_negative: "潜在负面影响" },
      },
    },
    activeReportId: "report-1",
    activeReportCapabilities: { report_profile_id: "hkex_zh_hant@1" },
    applyAuthoritativeReportState: vi.fn().mockResolvedValue(undefined),
    applyServerReportUpdate: vi.fn(),
  }),
}));

vi.mock("@/lib/active-report-scope", () => ({
  activeReportScope: () => ({
    status: "ready",
    collectsMaterialityAssessment: true,
    allowedMetricKeys: [],
  }),
}));

const assessmentFixture = {
  state_seq: 1,
  score_scale: { minimumExclusive: 0, maximum: 5, multipleOf: 0.1 },
  topics: [
    { assessmentTopicId: "t1", name: "议题一", dimension: "环境" },
    { assessmentTopicId: "t2", name: "议题二", dimension: "社会" },
    { assessmentTopicId: "t3", name: "议题三", dimension: "治理" },
    { assessmentTopicId: "t4", name: "议题四", dimension: "环境" },
  ],
  current: {
    threshold: { financial: 4, impact: 4 },
    scores: [
      { assessmentTopicId: "t1", financialScore: 4.5, impactScore: 4.5 },
      { assessmentTopicId: "t2", financialScore: 3, impactScore: 4.5 },
      { assessmentTopicId: "t3", financialScore: 4.5, impactScore: 3 },
      { assessmentTopicId: "t4", financialScore: 2, impactScore: 2 },
    ],
  },
  resolved: {
    reportingYear: 2026,
    threshold: { financial: 4, impact: 4 },
    counts: { dual: 1, impact_only: 1, financial_only: 1, non_material: 1, total: 4 },
    topics: [
      { assessmentTopicId: "t1", name: "议题一", dimension: "环境", determination: "scored", materiality: "dual", financialScore: 4.5, impactScore: 4.5 },
      { assessmentTopicId: "t2", name: "议题二", dimension: "社会", determination: "scored", materiality: "impact", financialScore: 3, impactScore: 4.5 },
      { assessmentTopicId: "t3", name: "议题三", dimension: "治理", determination: "scored", materiality: "financial", financialScore: 4.5, impactScore: 3 },
      { assessmentTopicId: "t4", name: "议题四", dimension: "环境", determination: "scored", materiality: "non", financialScore: 2, impactScore: 2 },
    ],
  },
};

vi.mock("@/lib/api", () => ({
  fetchAssessmentInput: vi.fn(() => Promise.resolve(assessmentFixture)),
  putAssessmentInput: vi.fn(),
  downloadAssessmentTemplate: vi.fn(),
  importAssessmentWorkbook: vi.fn(),
  StructuredInputConflictError: class StructuredInputConflictError extends Error {},
}));

import IntakeScoringPage from "./page";
import { QUADRANT_COLORS } from "./matrix";

const MATRIX_TITLE = "重要性議題矩陣";

afterEach(cleanup);

function pointShown(topicId: string): string | null {
  const node = document.querySelector(`[data-topic-id="${topicId}"]`);
  return node?.getAttribute("data-shown") ?? null;
}

describe("评分页分类图例交互", () => {
  it("默认全显：矩阵散点全部可见、清单完整", async () => {
    render(<IntakeScoringPage />);
    await screen.findByRole("group", { name: MATRIX_TITLE });
    expect(pointShown("t1")).toBe("true");
    expect(pointShown("t4")).toBe("true");
    // 清单行与在线表单行各一处。
    expect(screen.getAllByText("议题一").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: /高度重要/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("点击图例即时淡出对应散点并过滤清单，完整结果恢复全显", async () => {
    render(<IntakeScoringPage />);
    await screen.findByRole("group", { name: MATRIX_TITLE });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /高度重要/ }));
    });
    // 散点淡出保位（仍在 DOM），不发网络请求、不换图。
    expect(pointShown("t1")).toBe("false");
    expect(pointShown("t2")).toBe("true");
    // 清单行（span）隐藏，表单行保留。
    expect(screen.queryByText("议题一", { selector: "span" })).toBeNull();
    expect(screen.getByText("议题二", { selector: "span" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /高度重要/ }).getAttribute("aria-pressed")).toBe("false");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /完整结果/ }));
    });
    expect(pointShown("t1")).toBe("true");
    expect(screen.getByText("议题一", { selector: "span" })).toBeTruthy();
  });

  it("图题、坐标轴、阈值和散点使用港交所繁中包词汇", async () => {
    render(<IntakeScoringPage />);
    const matrix = await screen.findByRole("group", { name: MATRIX_TITLE });
    expect(screen.getByRole("heading", { name: MATRIX_TITLE })).toBeTruthy();
    expect([...matrix.querySelectorAll(".gs-matrix-axis-title")].map((axis) => axis.textContent))
      .toEqual(["對持份者的重要性", "對業務的重要性"]);
    expect(matrix.querySelector("desc")?.textContent).toContain("對業務的重要性 4");
    expect(screen.getByRole("textbox", { name: "對業務的重要性阈值" })).toBeTruthy();
    expect(matrix.querySelector('[data-topic-id="t1"]')?.getAttribute("aria-label")).toContain("议题一");
  });
});

describe("矩阵四象限底色", () => {
  function quadrant(materiality: string): SVGRectElement | null {
    return document.querySelector(`[data-quadrant="${materiality}"]`);
  }

  it("四个象限使用与图例一致的底色", async () => {
    render(<IntakeScoringPage />);
    await screen.findByRole("group", { name: MATRIX_TITLE });

    expect(new Set(Object.values(QUADRANT_COLORS)).size).toBe(4);
    for (const [materiality, color] of Object.entries(QUADRANT_COLORS)) {
      const rect = quadrant(materiality);
      expect(rect, `缺少 ${materiality} 象限底色`).toBeTruthy();
      expect(rect?.getAttribute("fill")).toBe(color);
      // 象限必须有实际面积，否则等同于没画。
      expect(Number(rect?.getAttribute("width"))).toBeGreaterThan(0);
      expect(Number(rect?.getAttribute("height"))).toBeGreaterThan(0);
    }
    const swatches = document.querySelectorAll<HTMLElement>(".gs-matrix-swatch");
    const reference = document.createElement("span");
    const expected = (["dual", "impact", "financial", "non"] as const).map((materiality) => {
      reference.style.backgroundColor = QUADRANT_COLORS[materiality];
      return reference.style.backgroundColor;
    });
    expect(Array.from(swatches, (element) => element.style.backgroundColor)).toEqual(expected);
  });

  it("四象限等面积：阈值十字落在几何中心", async () => {
    render(<IntakeScoringPage />);
    await screen.findByRole("group", { name: MATRIX_TITLE });

    const size = (materiality: string) => {
      const rect = quadrant(materiality);
      return { w: Number(rect?.getAttribute("width")), h: Number(rect?.getAttribute("height")) };
    };
    // 左右两列等宽、上下两行等高（浮点留 0.01 容差）——否则面积最大的「非重要」象限
    // 会在视觉上压过「双重重要」，与语义相反。
    expect(size("dual").w).toBeCloseTo(size("impact").w, 2);
    expect(size("financial").w).toBeCloseTo(size("non").w, 2);
    expect(size("dual").h).toBeCloseTo(size("financial").h, 2);
    expect(size("impact").h).toBeCloseTo(size("non").h, 2);
  });

  it("象限底色常驻：图例过滤只淡出散点，不删减象限", async () => {
    render(<IntakeScoringPage />);
    await screen.findByRole("group", { name: MATRIX_TITLE });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /高度重要/ }));
    });
    expect(pointShown("t1")).toBe("false");
    for (const [materiality, color] of Object.entries(QUADRANT_COLORS)) {
      expect(quadrant(materiality), `过滤后丢失 ${materiality} 象限`).toBeTruthy();
      expect(quadrant(materiality)?.getAttribute("fill")).toBe(color);
    }
  });
});
