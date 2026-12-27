import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { Task } from "../../api/types";
import { exactTime } from "../../lib/format";
import { useNow } from "../../lib/time";

type Asks = Pick<Task, "user_action" | "open_decisions" | "open_optional_decisions" | "collab">;

const mustDecide = (task: Asks) => task.open_decisions > (task.open_optional_decisions ?? 0);

/** The manager wants to release it for others on GitHub (#326) and a person has to publish that. */
export const toRelease = (task: Asks) => task.collab?.state === "proposed";

/** The team waits for the user here. Optional decisions alone don't count: the work goes on without them. */
export const waitsForUser = (task: Asks) => !!task.user_action || mustDecide(task) || toRelease(task);

/** What a ticket that waits for the user wants, in a list. */
export const waitsFor = (task: Asks, t: TFunction): string => task.user_action || t(mustDecide(task) ? "decision.title" : "collab.proposal");

/** The tickets with something for the user: what the team waits for, and those with only optional decisions,
 * the earliest limit first. */
export function ticketsForUser(tasks: Task[]): { waiting: Task[]; optional: Task[] } {
  const limit = (task: Task) => (task.decide_by ? Date.parse(task.decide_by) : Infinity);
  const byNumber = (a: Task, b: Task) => a.number - b.number;
  return {
    waiting: tasks.filter(waitsForUser).sort(byNumber),
    optional: tasks
      .filter((task) => !waitsForUser(task) && task.open_decisions > 0)
      .sort((a, b) => (limit(a) === limit(b) ? byNumber(a, b) : limit(a) - limit(b))),
  };
}

/** The time limit of an optional decision in a few words ("until 16:00"), "" without one. */
export function useDecideBy(decideBy: string | null | undefined): string {
  const { t } = useTranslation();
  const now = useNow(decideBy ? 30_000 : 3_600_000);
  if (!decideBy) return "";
  return Date.parse(decideBy) <= now ? t("decision.timeUpShort") : t("decision.until", { when: exactTime(decideBy) });
}
