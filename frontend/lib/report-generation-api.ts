// ABOUTME(en): Starts and polls report generation and downloads generated Word files.
// ABOUTME: 所有响应先经后端同源合同解析；浏览器不推断内部阶段，也不请求内部审计包。

import { localApiFetch } from "./local-session";
import { parseErrorResponse } from "./api-error";
import { parseReportGeneration } from "./contract-parser";
import type {
  ReportArtifactProjection,
  ReportGenerationProjection,
  ReportGenerationStatus,
} from "./report-api.generated";

export type ReportGeneration = ReportGenerationProjection;
export type ReportGenerationArtifact = ReportArtifactProjection;
export type DownloadableReportArtifact = ReportArtifactProjection & {
  kind: "word" | "review";
};
export interface ReportGenerationIntent {
  reportId: string;
  reportStateSeq: number;
  /** 本次意图选定的生成模型；null 表示沿用服务端默认。 */
  modelId: string | null;
  idempotencyKey: string;
}

export function reportGenerationIntent(
  current: ReportGenerationIntent | null,
  reportId: string,
  reportStateSeq: number,
  createIdempotencyKey: () => string,
  modelId?: string | null,
): ReportGenerationIntent {
  // 模型是意图的一部分：服务端幂等比对含 model_id，若换模型仍复用同一把幂等键，
  // 请求会以「幂等键已用于其他输入」被拒，或在比对放宽时静默拿回旧模型的运行。
  const nextModelId = modelId ?? null;
  if (
    current?.reportId === reportId
    && current.reportStateSeq === reportStateSeq
    && (current.modelId ?? null) === nextModelId
  ) {
    return current;
  }
  return {
    reportId,
    reportStateSeq,
    modelId: nextModelId,
    idempotencyKey: createIdempotencyKey(),
  };
}

function reportUrl(reportId: string, suffix: string): string {
  return `/api/reports/${encodeURIComponent(reportId)}${suffix}`;
}

function parseGenerationForDisplay(value: unknown): ReportGeneration {
  const generation = parseReportGeneration(value);
  return {
    ...generation,
    artifacts: downloadableGenerationArtifacts(generation),
  };
}

export async function createReportGeneration(
  reportId: string,
  baseReportStateSeq: number,
  idempotencyKey: string,
  modelId?: string | null,
): Promise<ReportGeneration> {
  const response = await localApiFetch(reportUrl(reportId, "/generations"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      base_report_state_seq: baseReportStateSeq,
      idempotency_key: idempotencyKey,
      // 省略即由服务端用当前默认模型；给出时必须是服务端判定可选的注册 id。
      ...(modelId ? { model_id: modelId } : {}),
    }),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "无法发起报告生成");
  }
  return parseGenerationForDisplay(await response.json());
}

export async function fetchLatestReportGeneration(
  reportId: string,
): Promise<ReportGeneration | null> {
  const response = await localApiFetch(reportUrl(reportId, "/generations/latest"), {
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw await parseErrorResponse(response, "无法读取最新报告生成记录");
  }
  return parseGenerationForDisplay(await response.json());
}

export async function fetchReportGeneration(
  reportId: string,
  runId: string,
): Promise<ReportGeneration> {
  const response = await localApiFetch(
    reportUrl(reportId, `/generations/${encodeURIComponent(runId)}`),

  );
  if (!response.ok) {
    throw await parseErrorResponse(response, "无法读取报告生成进度");
  }
  return parseGenerationForDisplay(await response.json());
}

export function isReportGenerationActive(
  status: ReportGenerationStatus,
): boolean {
  return status === "queued" || status === "running";
}

export function downloadableGenerationArtifacts(
  generation: ReportGeneration,
): DownloadableReportArtifact[] {
  return generation.artifacts.filter(
    (artifact): artifact is DownloadableReportArtifact => (
      artifact.kind === "word" || artifact.kind === "review"
    ),
  );
}

export async function downloadReportGenerationArtifact(
  artifact: ReportGenerationArtifact,
): Promise<Blob> {
  const response = await localApiFetch(artifact.download_href);
  if (!response.ok) {
    throw await parseErrorResponse(response, "无法下载报告交付物");
  }
  return response.blob();
}
