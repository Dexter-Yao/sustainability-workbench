// ABOUTME: MatrixImage 视图过滤回归：全分类隐藏时占位不发请求；过滤参数透传后端渲染。
// @vitest-environment happy-dom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const fetchMatrixImage = vi.fn<(...args: unknown[]) => Promise<Blob>>();
fetchMatrixImage.mockResolvedValue(new Blob([], { type: "image/png" }));
vi.mock("@/lib/api", () => ({ fetchMatrixImage: (...args: unknown[]) => fetchMatrixImage(...args) }));

import { MatrixImage } from "./matrix-image";
import type { AssessmentResult } from "@/lib/schema";

const assessment: AssessmentResult = {
  reportingYear: 2026,
  threshold: { financial: 4, impact: 4 },
  topics: [
    { assessmentTopicId: "t1", determination: "scored", materiality: "dual", financialScore: 4.5, impactScore: 4.5 },
    { assessmentTopicId: "t4", determination: "scored", materiality: "non", financialScore: 2, impactScore: 2 },
  ],
};

afterEach(() => {
  cleanup();
  fetchMatrixImage.mockClear();
});

it("全分类隐藏时占位且不发请求", () => {
  render(<MatrixImage assessment={assessment} reportProfileId="hkex_en@1" visibleMaterialities={[]} />);
  expect(screen.getByText(/已隐藏全部分类/)).toBeTruthy();
  expect(fetchMatrixImage).not.toHaveBeenCalled();
});

it("按当前报告配置和筛选项渲染，并用报告图题标注图片", async () => {
  render(
    <MatrixImage
      assessment={assessment}
      reportProfileId="hkex_en@1"
      visibleMaterialities={["dual"]}
      caption="Materiality matrix"
    />,
  );
  await waitFor(() => expect(fetchMatrixImage).toHaveBeenCalledWith(assessment, "hkex_en@1", ["dual"]));
  expect(await screen.findByRole("img", { name: "Materiality matrix" })).toBeTruthy();
});
