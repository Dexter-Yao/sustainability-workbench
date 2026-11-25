// ABOUTME(en): The live scoring matrix shows threshold ticks and preserves the exact coordinates of every score.
// ABOUTME(en): Inline labels use available space. Focus or selection reveals the names and scores at any point.
import { useId, useState } from "react";
import type { AssessmentResult, Materiality, MaterialityThreshold, ScoredAssessmentResult } from "@/lib/schema";
import { interpolate } from "@/lib/i18n/dictionary";
import { useT } from "@/lib/i18n/locale-context";
import matrixColors from "../../../../backend/data/materiality_matrix_colors.json";

export const QUADRANT_COLORS: Readonly<Record<Materiality, string>> = matrixColors.quadrants;

const WIDTH = 480;
const HEIGHT = 324;
const PLOT = { left: 38, right: 468, top: 26, bottom: 280 };
const LABEL_SIZE = 11.5;
const LABEL_HEIGHT = 16;

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface MatrixPoint {
  topic: ScoredAssessmentResult;
  name: string;
  x: number;
  y: number;
  shown: boolean;
}

function overlaps(a: Box, b: Box): boolean {
  const gap = 3;
  return a.x < b.x + b.width + gap && b.x < a.x + a.width + gap
    && a.y < b.y + b.height + gap && b.y < a.y + a.height + gap;
}

function placeLabels(points: MatrixPoint[]): Map<string, Box> {
  const placed = new Map<string, Box>();
  const occupied = points.map(({ x, y }) => ({ x: x - 5, y: y - 5, width: 10, height: 10 }));
  // Subject names that do not fit remain available through the point and the scoring rows.
  const ordered = [...points].sort((a, b) =>
    Number(b.topic.materiality === "dual") - Number(a.topic.materiality === "dual") || a.y - b.y || a.x - b.x,
  );
  for (const point of ordered) {
    const { x, y, name } = point;
    const width = Array.from(name).reduce((size, char) => size + LABEL_SIZE * (char.charCodeAt(0) > 0x2e80 ? 1 : 0.62), 0);
    const chosen = [
      [x + 9, y - LABEL_HEIGHT / 2],
      [x - 9 - width, y - LABEL_HEIGHT / 2],
      [x - width / 2, y - LABEL_HEIGHT - 9],
      [x - width / 2, y + 9],
    ].map(([left, top]) => ({ x: left, y: top, width, height: LABEL_HEIGHT }))
      .find((box) =>
        box.x >= PLOT.left + 4 && box.x + box.width <= PLOT.right - 4
        && box.y >= PLOT.top + 4 && box.y + box.height <= PLOT.bottom - 4
        && !occupied.some((other) => overlaps(box, other)),
      );
    if (chosen) {
      placed.set(point.topic.assessmentTopicId, chosen);
      occupied.push(chosen);
    }
  }
  return placed;
}

function axisTicks(threshold: number, radius: number, maximum: number, pixels: number): number[] {
  const step = radius <= 1.4 ? 0.5 : 1;
  const first = Math.max(0, Math.ceil((threshold - radius) / step));
  const last = Math.floor(Math.min(maximum, threshold + radius) / step);
  const majors = Array.from({ length: Math.max(0, last - first + 1) }, (_, index) => (first + index) * step)
    .filter((value) => Math.abs(value - threshold) * pixels / (2 * radius) >= 24);
  return [...majors, threshold].sort((a, b) => a - b);
}

/** Classifies live drafts with the same inclusive thresholds as assessment_classify.classify_materiality. */
export function classifyPreviewMateriality(
  financial: number,
  impact: number,
  threshold: MaterialityThreshold,
): Materiality {
  const financialMaterial = financial >= threshold.financial;
  const impactMaterial = impact >= threshold.impact;
  if (financialMaterial && impactMaterial) return "dual";
  if (financialMaterial) return "financial";
  if (impactMaterial) return "impact";
  return "non";
}

export function MaterialityMatrix({
  title,
  topics,
  threshold,
  visibleMaterialities,
  topicNames,
  scoreMax,
  axisLabels,
}: {
  title: string;
  topics: AssessmentResult["topics"];
  threshold: MaterialityThreshold;
  visibleMaterialities?: ReadonlySet<Materiality>;
  topicNames?: Record<string, string>;
  scoreMax?: number;
  axisLabels: { financial: string; impact: string };
}) {
  const t = useT();
  const thresholdDescriptionId = useId();
  const [inspectedId, setInspectedId] = useState<string | null>(null);
  const scored = topics.filter(
    (topic): topic is ScoredAssessmentResult => topic.determination === "scored",
  );
  const width = PLOT.right - PLOT.left;
  const height = PLOT.bottom - PLOT.top;
  const maximum = scoreMax ?? Math.max(threshold.financial, threshold.impact) + 1;
  const radius = Math.max(
    0.5,
    ...(scored.length
      ? scored.flatMap((topic) => [
        Math.abs(topic.financialScore - threshold.financial),
        Math.abs(topic.impactScore - threshold.impact),
      ])
      : [threshold.financial, threshold.impact, maximum - threshold.financial, maximum - threshold.impact]),
  ) * 1.18;
  const px = (value: number) => PLOT.left + width / 2 + (value - threshold.financial) * width / (2 * radius);
  const py = (value: number) => PLOT.top + height / 2 - (value - threshold.impact) * height / (2 * radius);
  const tx = px(threshold.financial);
  const ty = py(threshold.impact);
  const points = scored.map((topic): MatrixPoint => ({
    topic,
    name: topicNames?.[topic.assessmentTopicId] ?? topic.assessmentTopicId,
    x: px(topic.financialScore),
    y: py(topic.impactScore),
    shown: visibleMaterialities?.has(topic.materiality) ?? true,
  }));
  const visiblePoints = points.filter((point) => point.shown);
  const labels = placeLabels(visiblePoints);
  const inspected = visiblePoints.find(({ topic }) => topic.assessmentTopicId === inspectedId);
  const inspectedNames = inspected
    ? visiblePoints.filter(({ x, y }) => x === inspected.x && y === inspected.y).map(({ name }) => name)
    : [];
  const pointScores = (topic: ScoredAssessmentResult) => interpolate(t.scoring.pointScores, {
    financialAxis: axisLabels.financial, financial: topic.financialScore,
    impactAxis: axisLabels.impact, impact: topic.impactScore,
  });

  return (
    <div className="gs-matrix-plot">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        width="100%"
        role="group"
        aria-label={title}
        aria-describedby={thresholdDescriptionId}
      >
        <desc id={thresholdDescriptionId}>
          {interpolate(t.scoring.matrixThresholdDescription, {
            financialAxis: axisLabels.financial, financial: threshold.financial,
            impactAxis: axisLabels.impact, impact: threshold.impact,
          })}
        </desc>
        {([
          ["impact", PLOT.left, PLOT.top],
          ["dual", tx, PLOT.top],
          ["non", PLOT.left, ty],
          ["financial", tx, ty],
        ] as const).map(([materiality, x, y]) => (
          <rect key={materiality} data-quadrant={materiality} x={x} y={y}
            width={width / 2} height={height / 2} fill={QUADRANT_COLORS[materiality]} />
        ))}
        <g aria-hidden="true">
          {axisTicks(threshold.financial, radius, maximum, width).map((value) => {
            const x = px(value);
            const isThreshold = value === threshold.financial;
            return (
              <g key={value}>
                <line x1={x} x2={x} y1={PLOT.top} y2={PLOT.bottom} className={isThreshold ? "gs-matrix-threshold" : "gs-matrix-gridline"} />
                <text x={x} y={PLOT.bottom + 16} textAnchor="middle" className={isThreshold ? "gs-matrix-threshold-text" : "gs-matrix-tick"}>
                  {value}
                </text>
              </g>
            );
          })}
          {axisTicks(threshold.impact, radius, maximum, height).map((value) => {
            const y = py(value);
            const isThreshold = value === threshold.impact;
            return (
              <g key={value}>
                <line x1={PLOT.left} x2={PLOT.right} y1={y} y2={y} className={isThreshold ? "gs-matrix-threshold" : "gs-matrix-gridline"} />
                <text x={PLOT.left - 8} y={y} textAnchor="end" dominantBaseline="central" className={isThreshold ? "gs-matrix-threshold-text" : "gs-matrix-tick"}>
                  {value}
                </text>
              </g>
            );
          })}
          <path d={`M ${PLOT.left} ${PLOT.top} V ${PLOT.bottom} H ${PLOT.right}`} fill="none" className="gs-matrix-axis" />
          <text x={PLOT.left} y={15} className="gs-matrix-axis-title">{axisLabels.impact}</text>
          <text x={PLOT.right} y={316} textAnchor="end" className="gs-matrix-axis-title">{axisLabels.financial}</text>
        </g>
        {points.map(({ topic, name, x, y, shown }) => {
          const id = topic.assessmentTopicId;
          return (
            <g
              key={id}
              data-topic-id={id}
              data-shown={shown}
              data-inspected={inspected?.x === x && inspected?.y === y && shown}
              className="gs-matrix-point"
              role={shown ? "button" : undefined}
              tabIndex={shown ? 0 : undefined}
              aria-hidden={shown ? undefined : true}
              aria-label={shown ? `${name} · ${pointScores(topic)}` : undefined}
              onPointerEnter={() => setInspectedId(id)}
              onFocus={() => setInspectedId(id)}
              onClick={() => setInspectedId(id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  setInspectedId(id);
                }
              }}
            >
              <circle cx={x} cy={y} r={11} fill="transparent" />
              <circle cx={x} cy={y} r={5} className="gs-matrix-dot"
                fill={topic.materiality === "dual" ? matrixColors.priorityPoint : matrixColors.point} />
            </g>
          );
        })}
        <g aria-hidden="true" pointerEvents="none">
          {visiblePoints.map(({ topic, name }) => {
            const box = labels.get(topic.assessmentTopicId);
            return box ? (
              <text key={topic.assessmentTopicId} x={box.x} y={box.y + 12} fontSize={LABEL_SIZE} className="gs-matrix-label">{name}</text>
            ) : null;
          })}
          {points.length === 0 && (
            <text x={tx} y={ty - 11} fontSize="13" fill="var(--muted-foreground)" textAnchor="middle">{t.scoring.matrixEmptyHint}</text>
          )}
        </g>
      </svg>
      {points.length > 0 && (
        <div className="gs-matrix-detail" role="status">
          {inspected
            ? <><strong>{inspectedNames.join(" / ")}</strong><span>{pointScores(inspected.topic)}</span></>
            : visiblePoints.length ? t.scoring.matrixInspectHint : t.documentNodes.matrixAllHidden}
        </div>
      )}
    </div>
  );
}
