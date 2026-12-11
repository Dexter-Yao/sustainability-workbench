// ABOUTME(en): Sends only the current screen ID and error category to the local report log.
import { localApiFetch } from "./local-session";

type FrontendErrorKind =
  | "render_error"
  | "unhandled_rejection"
  | "runtime_error"
  | "chunk_load_error";

export async function reportPageError(
  reportId: string,
  screenId: string,
  kind: FrontendErrorKind,
): Promise<void> {
  try {
    await localApiFetch(
      `/api/reports/${encodeURIComponent(reportId)}/telemetry/page-error`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ screen_id: screenId, kind }),
        keepalive: true,
      },
    );
  } catch {
    // A failed diagnostic write must never interrupt editing.
  }
}

/** 依错误形态归档：具体消息可能含用户填写的企业信息，不出浏览器。 */
export function classifyError(error: unknown): FrontendErrorKind {
  const text = error instanceof Error ? `${error.name} ${error.message}` : String(error);
  if (/ChunkLoadError|Loading chunk|dynamically imported module/i.test(text)) {
    return "chunk_load_error";
  }
  return "runtime_error";
}
