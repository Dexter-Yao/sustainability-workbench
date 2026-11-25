// ABOUTME: 矩阵预览纯函数回归：增量预览分类与后端 assessment_classify 同源（边界值守护），
// ABOUTME: 空态画布常驻（四象限底色 + 阈值十字 + 提示），不因零散点退场。
// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";

import { classifyPreviewMateriality, MaterialityMatrix } from "./matrix";

const THRESHOLD = { financial: 4, impact: 4 };
const AXES = { financial: "财务重要性", impact: "影响重要性" };
const TITLE = "双重重要性议题矩阵";

afterEach(cleanup);

describe("classifyPreviewMateriality（与后端 classify_materiality 同源）", () => {
  it("四象限归属：阈值上沿为重要（>=）", () => {
    expect(classifyPreviewMateriality(4.5, 4.5, THRESHOLD)).toBe("dual");
    expect(classifyPreviewMateriality(4.5, 3, THRESHOLD)).toBe("financial");
    expect(classifyPreviewMateriality(3, 4.5, THRESHOLD)).toBe("impact");
    expect(classifyPreviewMateriality(3, 3, THRESHOLD)).toBe("non");
  });

  it("恰等于阈值判为重要（与后端一致）", () => {
    expect(classifyPreviewMateriality(4, 4, THRESHOLD)).toBe("dual");
    expect(classifyPreviewMateriality(4, 2, THRESHOLD)).toBe("financial");
    expect(classifyPreviewMateriality(2, 4, THRESHOLD)).toBe("impact");
  });

  it("阈值调整即时改变归属", () => {
    expect(classifyPreviewMateriality(3.5, 3.5, THRESHOLD)).toBe("non");
    expect(classifyPreviewMateriality(3.5, 3.5, { financial: 3, impact: 3 })).toBe("dual");
  });
});

describe("矩阵空态画布", () => {
  it("零散点仍绘制四象限底色、阈值十字与空态提示", () => {
    const html = renderToStaticMarkup(
      <MaterialityMatrix title={TITLE} axisLabels={AXES} topics={[]} threshold={THRESHOLD} scoreMax={5} />,
    );
    expect(html).toContain('role="group"');
    for (const materiality of ["dual", "financial", "impact", "non"]) {
      expect(html, `缺少 ${materiality} 象限底色`).toContain(`data-quadrant="${materiality}"`);
    }
    expect(html).toContain("完成议题评分后，议题将实时落入对应象限");
  });
});

it("shows exact threshold ticks and exposes coincident topics and scores through keyboard focus", () => {
  render(
    <MaterialityMatrix
      title={TITLE}
      axisLabels={AXES}
      threshold={{ financial: 3.8, impact: 4.2 }}
      scoreMax={5}
      topicNames={{ energy: "能源管理", climate: "应对气候变化" }}
      topics={["energy", "climate"].map((assessmentTopicId) => ({
        assessmentTopicId, determination: "scored", materiality: "dual", financialScore: 4.1, impactScore: 4.5,
      }))}
    />,
  );
  const chart = screen.getByRole("group", { name: TITLE });
  expect([...chart.querySelectorAll(".gs-matrix-threshold-text")].map((tick) => tick.textContent)).toEqual(["3.8", "4.2"]);
  const point = within(chart).getByRole("button", { name: /^能源管理/ });
  expect(point.getAttribute("tabindex")).toBe("0");
  fireEvent.focus(point);
  expect(screen.getByRole("status").textContent).toContain("能源管理 / 应对气候变化");
  expect(screen.getByRole("status").textContent).toContain("财务重要性 4.1 · 影响重要性 4.5");
});
