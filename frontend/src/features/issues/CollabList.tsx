import clsx from "clsx";
import { Handshake, Ticket } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useCollab } from "../../api/queries";
import type { CollabRelease } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import { Badge, Button, EmptyState, ErrorText, Segmented, Spinner } from "../../components/ui";
import { formatDateTime, timeAgo } from "../../lib/format";
import { useShell } from "../layout/shell-context";
import { CollabPanel } from "./Collab";
import { IssueLayout } from "./IssueLayout";

const FILTERS = ["active", "past"] as const;
type Filter = (typeof FILTERS)[number];
const OVER: CollabRelease["state"][] = ["done", "rejected", "ended"];

/** The tickets released for others on GitHub (#326): what waits for a decision first, then who has what, and what is over. */
export function CollabList({ tabs }: { tabs: ReactNode }) {
  const { t } = useTranslation();
  const { project } = useShell();
  const [filter, setFilter] = useState<Filter>("active");
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState(false);
  const active = useCollab(project.id);
  const all = useCollab(project.id, "all");
  const page = filter === "active" ? active : all;
  const items =
    filter === "active"
      ? [...(active.data?.items ?? [])].sort((a, b) => Number(b.state === "proposed") - Number(a.state === "proposed"))
      : (all.data?.items ?? []).filter((r) => OVER.includes(r.state));
  // One just decided stays open next to the list it left.
  const shown = [...(active.data?.items ?? []), ...(all.data?.items ?? [])].find((r) => r.id === selected);
  const first = items[0]?.id ?? null;

  useEffect(() => {
    if (page.data && !detail && !shown) setSelected(first);
  }, [page.data, detail, shown, first]);

  return (
    <IssueLayout
      detail={detail}
      back={t("collab.tab")}
      onBack={() => setDetail(false)}
      list={
        <>
          <div className="space-y-2 border-b border-line p-2.5">
            {tabs}
            <Segmented<Filter>
              aria-label={t("issues.state")}
              value={filter}
              onChange={(f) => {
                setFilter(f);
                setSelected(null);
                setDetail(false);
              }}
              options={FILTERS.map((f) => ({ value: f, label: t(`collab.filter.${f}`) }))}
            />
          </div>
          <ul className="scroll-thin flex-1 overflow-y-auto">
            {items.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  data-part="collab-row"
                  onClick={() => {
                    setSelected(r.id);
                    setDetail(true);
                  }}
                  className={clsx("w-full border-b border-line px-2.5 py-2 text-left", selected === r.id ? "bg-sunk" : "hover:bg-sunk")}
                >
                  <div className="flex items-center gap-1.5">
                    {r.number && <span className="shrink-0 text-fg-3 tabular-nums">#{r.number}</span>}
                    <span className={clsx("min-w-0 flex-1 truncate", OVER.includes(r.state) && "text-fg-3")}>{r.title}</span>
                    {r.task_number !== null && (
                      <span className="flex shrink-0 items-center gap-0.5 text-fg-2 tabular-nums" title={t("issues.linkedTo", { number: r.task_number })}>
                        <Ticket className="size-3.5" />#{r.task_number}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1 text-fg-3">
                    <State release={r} />
                    {r.taker && <span className="min-w-0 truncate">· {r.taker}</span>}
                    {r.error && <span className="shrink-0 text-you-fg">· {t("collab.failed")}</span>}
                    <span className="ml-auto shrink-0 pl-1">{timeAgo(r.changed_at)}</span>
                  </div>
                </button>
              </li>
            ))}
            {page.data && items.length === 0 && <li className="px-2 py-6 text-center text-fg-3">{t(`collab.empty.${filter}`)}</li>}
            {!page.data && !page.error && (
              <li className="flex justify-center py-6">
                <Spinner className="size-5" />
              </li>
            )}
          </ul>
          <ErrorText error={page.error} />
        </>
      }
    >
      {shown ? (
        <Release key={shown.id} release={shown} />
      ) : page.data ? (
        <EmptyState icon={<Handshake className="size-10" />} title={t("collab.tab")}>
          <p>{t("collab.hint")}</p>
        </EmptyState>
      ) : null}
    </IssueLayout>
  );
}

function State({ release }: { release: CollabRelease }) {
  const { t } = useTranslation();
  return <span className={clsx("shrink-0", release.state === "proposed" && "font-semibold text-you-fg", release.state === "done" && "text-ok")}>{t(`collab.state.${release.state}`)}</span>;
}

function Release({ release: r }: { release: CollabRelease }) {
  const { t } = useTranslation();
  const { openTask } = useShell();
  return (
    <article data-part="collab-release" className="mx-auto max-w-3xl space-y-4 px-4 py-4 md:px-6">
      <header className="space-y-2 pr-10">
        <h2 className="font-extrabold break-words">
          {r.task_number !== null && <span className="mr-1.5 font-normal text-fg-3">#{r.task_number}</span>}
          {r.task_title || r.title}
        </h2>
        <Badge>
          <State release={r} />
        </Badge>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-fg-3">
          <dt>{t("collab.proposed")}</dt>
          <dd className="min-w-0 break-words">{[r.author, formatDateTime(r.created_at)].filter(Boolean).join(" · ")}</dd>
          {r.published_at && (
            <>
              <dt>{t("collab.published")}</dt>
              <dd className="min-w-0 break-words">{formatDateTime(r.published_at)}</dd>
            </>
          )}
          {r.decided_by && (
            <>
              <dt>{t("collab.decidedBy")}</dt>
              <dd className="min-w-0 break-words">{r.decided_by}</dd>
            </>
          )}
        </dl>
      </header>
      {r.task_id !== null && (
        <Button icon={<Ticket className="size-4" />} onClick={() => openTask(r.task_id!)}>
          {t("issues.openTicket", { number: r.task_number })}
        </Button>
      )}
      <CollabPanel release={r} />
      {r.state !== "proposed" && (
        <section className="space-y-2">
          <h3 className="caps border-b-2 border-fg pb-1">{t(r.published_at ? "collab.publicPart" : "collab.proposedPart")}</h3>
          <p className="font-semibold break-words">{r.title}</p>
          <Markdown>{r.body}</Markdown>
        </section>
      )}
    </article>
  );
}
