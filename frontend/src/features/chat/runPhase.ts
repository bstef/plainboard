import { useEffect, useState } from "react";
import type { TFunction } from "i18next";
import { useRunPhase } from "../../api/events";
import type { Run, RunPhase } from "../../api/types";

/** A phase shows once it has lasted this long; the one before it stays until then, but not longer than STALE_MS. */
const SETTLED_MS = 1000;
const STALE_MS = 3000;

const age = (phase: RunPhase) => Date.now() - Date.parse(phase.since);
type Shown = { run: number; phase: RunPhase } | null;

/** What the agent's turn does or waits for, without what lasts only a moment. */
export function useSettledPhase(run: Run | undefined): { shown: RunPhase | null; reads: RunPhase["reads"] } {
  const phase = useRunPhase(run);
  const id = run?.id;
  const settled = (): Shown => (id !== undefined && phase && age(phase) >= SETTLED_MS ? { run: id, phase } : null);
  const [last, setLast] = useState<Shown>(settled);
  const now = last && last.run === id ? last.phase : null;
  const n = phase?.n;
  useEffect(() => {
    if (id === undefined || !phase) return;
    const timer = window.setTimeout(() => setLast({ run: id, phase }), Math.min(SETTLED_MS, Math.max(0, SETTLED_MS - age(phase))));
    return () => window.clearTimeout(timer);
  }, [id, n]);
  const stale = !!now && now.n !== n;
  useEffect(() => {
    if (!stale) return;
    const timer = window.setTimeout(() => setLast(null), STALE_MS);
    return () => window.clearTimeout(timer);
  }, [stale]);
  return { shown: now ?? settled()?.phase ?? null, reads: phase?.reads ?? "" };
}

const STEPS: Record<string, string> = {
  Bash: "command",
  Read: "read",
  Glob: "read",
  Grep: "read",
  LS: "read",
  ViewImage: "read",
  Edit: "edit",
  MultiEdit: "edit",
  Write: "edit",
  NotebookEdit: "edit",
  WebFetch: "web",
  WebSearch: "web",
  Task: "helpers",
  Agent: "helpers",
  mcp__plainboard__wait_job: "job",
  mcp__plainboard__start_job: "job",
  mcp__plainboard__ask_agent: "ask",
};

/** A phase in plain words, to follow the agent's name; null: nothing to say about it. */
export function phaseText(t: TFunction, phase: RunPhase): string | null {
  const { name, detail } = phase;
  if (name === "step") {
    const step = STEPS[detail] ?? (detail.startsWith("mcp__plainboard__") ? "board" : undefined);
    return step ? t(`chat.phase.step.${step}`) : t("chat.phase.step.other", { tool: toolLabel(detail) });
  }
  if (name === "model" && !detail) return t("chat.phase.modelUnnamed");
  return t(`chat.phase.${name}`, { detail, defaultValue: "" }) || null;
}

export function toolLabel(name: string): string {
  return name.replace(/^mcp__plainboard__/, "").replace(/^mcp__([^_]+)__/, "$1 · ");
}
