// ABOUTME(en): Previews the materiality matrix from the same profile-specific renderer used for Word.
// ABOUTME: 编辑台防抖请求，重绘时保留旧图；加载占位沿用宽幅图比例，blob URL 卸载即回收。
// ABOUTME: visibleMaterialities 为视图级过滤（交互预览）；不传完整渲染，全分类隐藏时占位不发请求。
"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { fetchMatrixImage } from "@/lib/api";
import { useT } from "@/lib/i18n/locale-context";
import type { AssessmentResult, Materiality } from "@/lib/schema";

export function MatrixImage({
  assessment,
  reportProfileId,
  caption,
  fallback = null,
  maxWidth = 520,
  visibleMaterialities,
}: {
  assessment: AssessmentResult | null | undefined;
  reportProfileId: string;
  caption?: string | null;
  fallback?: ReactNode;
  maxWidth?: number;
  visibleMaterialities?: readonly Materiality[];
}) {
  const t = useT();
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const urlRef = useRef<string | null>(null);
  const topicCount = assessment?.topics?.length ?? 0;
  const visibleKey = visibleMaterialities?.join(",") ?? "";
  const allHidden = visibleMaterialities !== undefined && visibleMaterialities.length === 0;

  // 评估变化（含拖阈值重分类）→ 防抖请求后端重渲染；保留旧图直到新图就绪，避免拖动时闪烁。
  // setState 仅在异步回调中调用（不在 effect 同步体内），无议题时由渲染层回退 fallback。
  useEffect(() => {
    if (!assessment || topicCount === 0 || allHidden) return;
    let alive = true;
    const timer = setTimeout(() => {
      fetchMatrixImage(
        assessment,
        reportProfileId,
        visibleKey ? (visibleKey.split(",") as Materiality[]) : undefined,
      )
        .then((blob) => {
          if (!alive) return;
          const next = URL.createObjectURL(blob);
          if (urlRef.current) URL.revokeObjectURL(urlRef.current);
          urlRef.current = next;
          setUrl(next);
          setFailed(false);
        })
        .catch(() => {
          if (alive) setFailed(true);
        });
    }, 400);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [assessment, allHidden, reportProfileId, topicCount, visibleKey]);

  useEffect(
    () => () => {
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    },
    [],
  );

  if (topicCount > 0 && allHidden) {
    return (
      <div
        style={{
          width: "100%",
          maxWidth,
          aspectRatio: "8 / 5",
          margin: "0 auto",
          display: "grid",
          placeItems: "center",
          fontSize: 12,
          color: "var(--muted-foreground)",
        }}
      >
        {t.documentNodes.matrixAllHidden}
      </div>
    );
  }
  if (topicCount > 0 && url) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={url}
        alt={caption ?? t.scoring.matrixHeading}
        style={{ display: "block", width: "100%", maxWidth, margin: "0 auto" }}
      />
    );
  }
  if (topicCount > 0 && failed) {
    return <>{fallback ?? <span style={{ fontSize: 12, color: "var(--muted-foreground)" }}>{t.documentNodes.matrixFailed}</span>}</>;
  }
  if (topicCount > 0) {
    // 有评估、后端图生成中：等尺寸占位，避免草图先显示再被后端图覆盖（双图闪烁）与布局跳动。
    return (
      <div
        style={{
          width: "100%",
          maxWidth,
          aspectRatio: "8 / 5",
          margin: "0 auto",
          display: "grid",
          placeItems: "center",
          fontSize: 12,
          color: "var(--muted-foreground)",
        }}
      >
        {t.documentNodes.matrixLoading}
      </div>
    );
  }
  return <>{fallback}</>;
}
