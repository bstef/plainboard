import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Ban, CircleDot, ExternalLink, Globe, GitMerge, GitPullRequest, Handshake, Send, Undo2, UserRoundX } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../../api/client";
import { qk, useCollab, useCollabSettings, useIssueSources } from "../../api/queries";
import type { CollabPull, CollabRelease } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import { Button, ErrorText, Field, Input, Textarea } from "../../components/ui";
import { useDraft } from "../../lib/drafts";
import { formatDateTime } from "../../lib/format";
import { useShell } from "../layout/shell-context";

type Action = "free" | "take-back" | "end";

/** What a person can do with a release in each state; the backend refuses what the moment does not allow. */
const ACTIONS: Partial<Record<CollabRelease["state"], Action[]>> = {
  open: ["take-back", "end"],
  taken: ["free", "take-back", "end"],
  taken_over: ["end"],
  started: ["free", "end"],
};
const ICONS: Record<Action, ReactNode> = { free: <UserRoundX className="size-4" />, "take-back": <Undo2 className="size-4" />, end: <Ban className="size-4" /> };

/** Sends something about a release and shows the result everywhere it stands: on the ticket, on its card and in Issues. */
function useRelease(release: CollabRelease) {
  const { project } = useShell();
  const qc = useQueryClient();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  const send = async (what: string, run: (path: string) => Promise<CollabRelease>, done?: (now: CollabRelease) => void) => {
    setBusy(what);
    setError(null);
    try {
      const now = await run(`/projects/${project.id}/collab/${release.id}`);
      done?.(now);
    } catch (err) {
      setError(err);
    } finally {
      // Also after a refusal: somebody else may have decided, or GitHub's answer now stands on the release.
      await Promise.all([
        qc.invalidateQueries({ queryKey: qk.issues(project.id) }),
        qc.invalidateQueries({ queryKey: qk.tasks(project.id) }),
        release.task_id !== null && qc.invalidateQueries({ queryKey: qk.task(release.task_id) }),
      ]).catch(() => undefined);
      setBusy("");
    }
  };
  return { busy, error, send };
}

/** A ticket released for others as a GitHub issue (#326): the manager's proposal to decide, or who has it.
 *  The same on the ticket and in Issues. `leave`: closes what it stands in before an issue opens. */
export function CollabPanel({ release, leave }: { release: CollabRelease; leave?: () => void }) {
  const { t } = useTranslation();
  const { project, canWrite, openIssue } = useShell();
  const act = useRelease(release);
  const { busy, error, send } = act;
  // GitHub's refusal of a publication is stored on the release: said once, and gone once it went through.
  const refused = error instanceof ApiError && error.status === 502 && (release.error || !["proposed", "publishing"].includes(release.state));
  const problem = (
    <>
      {release.error && (
        <p data-part="collab-error" className="break-words text-you-fg">
          {t(release.published_at ? "collab.githubError" : "collab.notPublished", { error: release.error })}
        </p>
      )}
      {!refused && <ErrorText error={error} />}
    </>
  );
  if (release.state === "proposed") return <Proposal release={release} act={act} problem={problem} />;

  const show = (id: number) => {
    leave?.();
    openIssue(id);
  };
  const who = release.taker;
  return (
    <section data-part="collab" data-state={release.state} className="space-y-3 rounded-sm bg-sunk p-3 ring-1 ring-line-2">
      <div className="space-y-1">
        <h3 className="flex items-center gap-1.5 font-semibold">
          <Handshake className="size-4 shrink-0" />
          <span className="min-w-0 break-words">{t(who ? `collab.headBy.${release.state}` : `collab.head.${release.state}`, { who })}</span>
        </h3>
        <p className="text-fg-2">{t(`collab.about.${release.state}`)}</p>
        {release.taker && release.taken_at && <p className="text-fg-3">{t("collab.since", { when: formatDateTime(release.taken_at) })}</p>}
        {release.note && <p className="break-words text-fg-2">{t("collab.note", { note: release.note })}</p>}
      </div>
      {(release.issue_id !== null || release.pulls.length > 0) && (
        <ul className="divide-y divide-line border-y border-line">
          {release.issue_id !== null && (
            <LinkRow icon={<CircleDot className="size-4" />} url={release.url} onOpen={() => show(release.issue_id!)}>
              {t("collab.issue", { number: release.number })}
            </LinkRow>
          )}
          {release.pulls.map((p) => (
            <LinkRow key={p.issue_id} icon={<PullIcon pull={p} />} url={p.url} onOpen={() => show(p.issue_id)}>
              {t("collab.pull", { number: p.number, author: p.author })} <span className="text-fg-3">· {t(`collab.pullState.${p.state}`)}</span>
            </LinkRow>
          ))}
        </ul>
      )}
      {problem}
      {canWrite && ACTIONS[release.state] && (
        <div className="flex flex-wrap gap-2">
          {ACTIONS[release.state]!.map((action) => (
            <Button
              key={action}
              icon={ICONS[action]}
              disabled={!!busy}
              loading={busy === action}
              onClick={() => confirm(t(`collab.confirm.${action}`, { who, project: project.name })) && void send(action, (path) => api.post(`${path}/${action}`))}
            >
              {t(`collab.action.${action}`)}
            </Button>
          ))}
        </div>
      )}
    </section>
  );
}

function PullIcon({ pull }: { pull: CollabPull }) {
  const Icon = pull.state === "merged" ? GitMerge : GitPullRequest;
  return <Icon className={clsx("size-4", pull.state === "open" && "text-ok")} />;
}

/** An issue or pull request: opens here, with GitHub's page next to it. */
function LinkRow({ icon, url, onOpen, children }: { icon: ReactNode; url: string; onOpen: () => void; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <li className="flex items-center gap-1.5">
      <button type="button" onClick={onOpen} className="flex min-h-9 min-w-0 flex-1 items-center gap-1.5 text-left hover:underline touch:min-h-11">
        <span className="shrink-0 text-fg-3">{icon}</span>
        <span className="min-w-0 break-words">{children}</span>
      </button>
      {url && (
        <a href={url} target="_blank" rel="noreferrer" className="inline-flex h-9 shrink-0 items-center gap-1.5 text-fg-2 hover:text-fg hover:underline touch:h-11">
          <ExternalLink className="size-4" />
          {t("collab.onGithub")}
        </a>
      )}
    </li>
  );
}

/** The manager's proposal: all that would be public, to change, publish or reject. */
function Proposal({ release, act, problem }: { release: CollabRelease; act: ReturnType<typeof useRelease>; problem: ReactNode }) {
  const { t } = useTranslation();
  const { project, canWrite } = useShell();
  const page = useCollab(project.id).data;
  const settings = useCollabSettings(project.id, canWrite).data;
  const repo = useIssueSources(project.id).data?.find((s) => s.id === settings?.source_id)?.repo;
  const [title, setTitle] = useDraft(`collab-title:${release.id}`, release.title);
  const [body, setBody] = useDraft(`collab-body:${release.id}`, release.body);
  const [reason, setReason] = useDraft(`collab-reject:${release.id}`);
  const [rejecting, setRejecting] = useState(false);
  // The manager can write it anew meanwhile: shown, unless something is typed here.
  const [base, setBase] = useState({ title: release.title, body: release.body });
  if (base.title !== release.title || base.body !== release.body) {
    setBase({ title: release.title, body: release.body });
    if (title === base.title) setTitle(release.title);
    if (body === base.body) setBody(release.body);
  }
  const { busy, error, send } = act;
  const privateText = error instanceof ApiError && error.status === 422;
  const empty = !title.trim() || !body.trim();
  const dirty = title.trim() !== release.title || body.trim() !== release.body;
  const stored = (now: CollabRelease) => {
    setTitle(now.title);
    setBody(now.body);
  };

  return (
    <section data-part="collab-proposal" className="space-y-3 rounded-sm bg-you-bg p-3 ring-1 ring-you">
      <div className="space-y-1">
        <h3 className="flex items-center gap-1.5 font-semibold text-you-fg">
          <Handshake className="size-4 shrink-0" />
          {t("collab.proposal")}
        </h3>
        <p className="text-fg-2">{t("collab.proposalHint", { author: release.author || t("collab.manager") })}</p>
        <p className="flex items-start gap-1.5 font-semibold">
          <Globe className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 break-words">{repo ? t("collab.publicAt", { repo }) : t("collab.public")}</span>
        </p>
      </div>
      {canWrite ? (
        <>
          <Field label={t("collab.publicTitle")}>
            <Input className="bg-bg" value={title} maxLength={300} aria-invalid={privateText || undefined} onChange={(e) => setTitle(e.target.value)} />
          </Field>
          <Field label={t("collab.publicText")}>
            <Textarea className="bg-bg" rows={5} value={body} aria-invalid={privateText || undefined} onChange={(e) => setBody(e.target.value)} />
          </Field>
        </>
      ) : (
        <div className="space-y-2 rounded-sm bg-bg p-3 ring-1 ring-line">
          <p className="font-semibold break-words">{release.title}</p>
          <Markdown>{release.body}</Markdown>
        </div>
      )}
      {privateText && problem}
      {page?.footer && (
        <Field group label={t("collab.footer")}>
          <div data-part="collab-footer" className="rounded-sm bg-bg px-3 py-2 text-fg-2 ring-1 ring-line">
            <Markdown>{page.footer.replace(/^-{3,}\s*/, "")}</Markdown>
          </div>
        </Field>
      )}
      {canWrite && <p className="text-fg-2">{t("collab.readIt")}</p>}
      {page && !page.enabled && <p className="text-fg-2">{t("collab.off")}</p>}
      {!privateText && problem}
      {!canWrite && <p className="text-fg-3">{t("members.readOnlyShort")}</p>}
      {canWrite &&
        (rejecting ? (
          <div className="space-y-2" data-part="collab-reject">
            <Field label={t("collab.reason")} hint={t("collab.reasonHint")}>
              <Textarea className="bg-bg" rows={2} maxLength={500} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="ghost" disabled={!!busy} onClick={() => setRejecting(false)}>
                {t("common.cancel")}
              </Button>
              <Button variant="primary" loading={busy === "reject"} disabled={!!busy} onClick={() => send("reject", (path) => api.post(`${path}/reject`, { reason: reason.trim() }), () => setReason(""))}>
                {t("collab.reject")}
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            {/* Always with the texts shown here: nothing goes out that was not on the screen. */}
            <Button variant="primary" icon={<Send className="size-4" />} loading={busy === "publish"} disabled={!!busy || empty || !page?.enabled} onClick={() => send("publish", (path) => api.post(`${path}/publish`, { title, body }), stored)}>
              {t("collab.publish")}
            </Button>
            <Button loading={busy === "save"} disabled={!!busy || empty || !dirty} onClick={() => send("save", (path) => api.patch(path, { title, body }), stored)}>
              {t("common.save")}
            </Button>
            <Button variant="ghost" disabled={!!busy} onClick={() => setRejecting(true)}>
              {t("collab.reject")}
            </Button>
            {dirty && <span className="text-fg-3">{t("settingsPage.unsaved")}</span>}
          </div>
        ))}
    </section>
  );
}
