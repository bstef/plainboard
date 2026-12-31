import { useQueryClient } from "@tanstack/react-query";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { qk, useAgents, useSecrets } from "../../api/queries";
import type { Agent, Secret } from "../../api/types";
import { AgentPicker, toggled } from "../../components/AgentPicker";
import { Button, ErrorText, IconButton, Input, Segmented } from "../../components/ui";
import { timeAgo } from "../../lib/format";
import { useOptimistic } from "../../lib/hooks";

const EMPTY = { name: "", value: "", description: "", all_agents: true, agent_ids: [] as number[] };

const toName = (value: string) => value.toUpperCase().replace(/[^A-Z0-9_]/g, "_");

/** Environment variables for agents. Saved right away; values are write-only. projectId null = all projects. */
export function SecretsEditor({ projectId }: { projectId: number | null }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const secrets = useSecrets(projectId);
  const agents = useAgents(projectId).data ?? [];
  const [draft, setDraft] = useState(EMPTY);
  const [error, setError] = useState<unknown>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: qk.secrets(projectId) });
  const run = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      await refresh();
      return true;
    } catch (err) {
      setError(err);
      return false;
    }
  };

  const add = async () => {
    const url = projectId === null ? "/secrets" : `/projects/${projectId}/secrets`;
    if (await run(() => api.post(url, draft))) setDraft(EMPTY);
  };

  return (
    <div className="space-y-2">
      {(secrets.data ?? []).map((secret) => (
        <SecretRow key={secret.id} secret={secret} agents={agents} onChange={run} />
      ))}
      <div className="grid gap-2 rounded-sm p-2 ring-1 ring-line sm:grid-cols-[1fr_1fr]">
        <Input placeholder="NPM_TOKEN" className="font-mono" value={draft.name} onChange={(e) => setDraft({ ...draft, name: toName(e.target.value) })} />
        <Input type="password" autoComplete="off" placeholder={t("secrets.value")} value={draft.value} onChange={(e) => setDraft({ ...draft, value: e.target.value })} />
        <Input className="sm:col-span-2" placeholder={t("secrets.description")} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
        {projectId !== null && (
          <div className="space-y-2 sm:col-span-2">
            <WhoGetsIt all={draft.all_agents} onChange={(all_agents) => setDraft({ ...draft, all_agents })} />
            {!draft.all_agents && (
              <AgentPicker
                label={t("secrets.who")}
                agents={agents.filter((a) => a.enabled)}
                chosen={draft.agent_ids}
                onToggle={(id) => setDraft({ ...draft, agent_ids: toggled(draft.agent_ids, id) })}
                empty={t("secrets.chooseAgents")}
              />
            )}
          </div>
        )}
        <div className="sm:col-span-2">
          <Button size="sm" icon={<Plus className="size-3.5" />} onClick={add} disabled={!draft.name || !draft.value || (!draft.all_agents && draft.agent_ids.length === 0)}>
            {t("secrets.add")}
          </Button>
        </div>
      </div>
      <p className="text-fg-3">{t(projectId === null ? "secrets.globalForAll" : "secrets.limits")}</p>
      <ErrorText error={error} />
    </div>
  );
}

function WhoGetsIt({ all, onChange }: { all: boolean; onChange: (all: boolean) => unknown }) {
  const { t } = useTranslation();
  return (
    <Segmented
      aria-label={t("secrets.who")}
      value={all ? "all" : "chosen"}
      onChange={(value) => onChange(value === "all")}
      options={[
        { value: "all", label: t("secrets.allAgents") },
        { value: "chosen", label: t("secrets.chosenAgents") },
      ]}
    />
  );
}

function SecretRow({ secret, agents, onChange }: { secret: Secret; agents: Agent[]; onChange: (action: () => Promise<unknown>) => Promise<boolean> }) {
  const { t } = useTranslation();
  const [value, setValue] = useState<string | null>(null);

  const patch = (body: Partial<Pick<Secret, "all_agents" | "agent_ids">>) => onChange(() => api.patch(`/secrets/${secret.id}`, body));
  const [agentIds, changeAgents] = useOptimistic(secret.agent_ids);
  // Those who have it now stay chosen: nobody loses it before a name is taken out.
  const limit = (all: boolean) => patch(all ? { all_agents: true } : { all_agents: false, agent_ids: agents.map((a) => a.id) });
  const toggle = (id: number) => void changeAgents(toggled(agentIds, id), (agent_ids) => patch({ agent_ids }));

  const remove = () => confirm(t("secrets.confirmDelete", { name: secret.name })) && onChange(() => api.del(`/secrets/${secret.id}`));
  const replace = async () => {
    if (value && (await onChange(() => api.patch(`/secrets/${secret.id}`, { value })))) setValue(null);
  };

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-sm px-2 py-1.5 ring-1 ring-line">
      <KeyRound className="size-3.5 shrink-0 text-fg-3" />
      <div className="min-w-0 flex-1">
        <div className="truncate font-mono font-medium">{secret.name}</div>
        <div className="truncate text-fg-3">
          {secret.description ? `${secret.description} · ` : ""}
          {t("secrets.updated", { when: timeAgo(secret.updated_at) })}
        </div>
      </div>
      {value === null ? (
        <Button size="sm" variant="ghost" onClick={() => setValue("")}>
          {t("secrets.replace")}
        </Button>
      ) : (
        <div className="flex w-full gap-2 sm:w-auto">
          <Input autoFocus type="password" autoComplete="off" placeholder={t("secrets.newValue")} value={value} onChange={(e) => setValue(e.target.value)} />
          <Button size="sm" variant="primary" onClick={replace} disabled={!value}>
            {t("common.save")}
          </Button>
          <Button size="sm" onClick={() => setValue(null)}>
            {t("common.cancel")}
          </Button>
        </div>
      )}
      <IconButton label={t("secrets.delete")} onClick={remove}>
        <Trash2 className="size-3.5" />
      </IconButton>
      {secret.project_id !== null && (
        <div className="w-full space-y-2">
          <WhoGetsIt all={secret.all_agents} onChange={limit} />
          {!secret.all_agents && (
            <AgentPicker
              label={t("secrets.who")}
              agents={agents.filter((a) => a.enabled || agentIds.includes(a.id))}
              chosen={agentIds}
              onToggle={toggle}
              empty={t("secrets.noAgents")}
            />
          )}
        </div>
      )}
    </div>
  );
}
