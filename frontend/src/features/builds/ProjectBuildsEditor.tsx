import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { qk, useBuildSettings, useMe, useSecrets } from "../../api/queries";
import type { ProjectBuildSettings, Secret } from "../../api/types";
import { SaveRow } from "../../components/SettingsLayout";
import { Button, Field, Input, Segmented, Spinner, Toggle } from "../../components/ui";
import { Mark } from "../flow/parts";
import { useShell } from "../layout/shell-context";

type Form = Pick<ProjectBuildSettings, "enabled" | "fallback" | "image" | "arm" | "secrets">;
const same = (a: Form, b: Form) => a.enabled === b.enabled && a.fallback === b.fallback && a.image === b.image && a.arm === b.arm && [...a.secrets].sort().join() === [...b.secrets].sort().join();

/** Whether the project's check runs use the build servers, and what happens when none can be used. */
export function ProjectBuildsEditor({ projectId }: { projectId: number }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { openSettings } = useShell();
  const admin = !!useMe()?.is_admin;
  const data = useBuildSettings(projectId).data;
  const own = useSecrets(projectId).data ?? [];
  // The installation's secrets, which the project may get too: only admins can read their names.
  const shared = useQuery({ queryKey: qk.secrets(null), queryFn: () => api.get<Secret[]>("/secrets"), enabled: admin }).data ?? [];
  const [draft, setDraft] = useState<Partial<Form>>({});
  if (!data) return <Spinner />;

  const form: Form = { enabled: data.enabled, fallback: data.fallback, image: data.image, arm: data.arm, secrets: data.secrets, ...draft };
  const set = (patch: Partial<Form>) => setDraft((d) => ({ ...d, ...patch }));
  const save = async () => {
    qc.setQueryData(qk.buildSettings(projectId), await api.put<ProjectBuildSettings>(`/projects/${projectId}/builds/settings`, form));
    setDraft({});
  };
  // A released name stays in the list also when its secret can't be read here.
  const names = [...new Set([...own, ...shared].map((s) => s.name).concat(form.secrets))].sort();
  const release = (name: string) => set({ secrets: form.secrets.includes(name) ? form.secrets.filter((n) => n !== name) : [...form.secrets, name] });

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <Toggle checked={form.enabled} onChange={(enabled) => set({ enabled })} label={<span className="font-semibold">{t("projectBuilds.enable")}</span>} />
        <p className="text-fg-3">{t("projectBuilds.enableHint")}</p>
      </div>

      <section className="space-y-2" data-part="project-build-servers">
        <h3 className="font-semibold">{t("projectBuilds.servers")}</h3>
        {data.servers.length > 0 ? (
          <ul>
            {data.servers.map((s) => (
              <li key={s.id} className="flex items-center gap-2 border-b border-line py-1.5">
                <Mark kind={s.state === "connected" ? "done" : s.state === "paused" ? "you" : "plan"} />
                <span className="min-w-0 flex-1 truncate font-medium">{s.name}</span>
                <span className="shrink-0 text-fg-2">{t(`buildServers.short.${s.state}`)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-fg-2">{t(admin ? "projectBuilds.noneAdmin" : "projectBuilds.none")}</p>
        )}
        {data.servers_reason && <p className="text-you-fg">{data.servers_reason}</p>}
        {admin && (
          <Button size="sm" onClick={() => openSettings("buildServers")}>
            {t(data.servers.length ? "projectBuilds.manage" : "projectBuilds.addServer")}
          </Button>
        )}
      </section>

      {form.enabled && (
        <>
          <Field group label={t("projectBuilds.fallback")} hint={t(`projectBuilds.fallbackHint.${form.fallback}`)}>
            <Segmented
              aria-label={t("projectBuilds.fallback")}
              value={form.fallback}
              onChange={(fallback) => set({ fallback })}
              options={(["runner", "wait"] as const).map((value) => ({ value, label: t(`projectBuilds.fallbacks.${value}`) }))}
              className="max-w-full flex-wrap"
            />
          </Field>
          <details open={!!(data.image || data.arm || data.secrets.length) || undefined}>
            <summary className="cursor-pointer text-fg-2 touch:py-2">{t("buildServers.advanced")}</summary>
            <div className="mt-3 space-y-4">
              <Field label={t("projectBuilds.image")} hint={t("projectBuilds.imageHint")}>
                <Input className="font-mono" value={form.image} maxLength={300} placeholder="rust:1-bookworm" autoCapitalize="none" spellCheck={false} onChange={(e) => set({ image: e.target.value.trim() })} />
              </Field>
              <div className="space-y-1">
                <Toggle checked={form.arm} onChange={(arm) => set({ arm })} label={t("projectBuilds.arm")} />
                <p className="text-fg-3">{t("projectBuilds.armHint")}</p>
              </div>
              <Field group label={t("projectBuilds.secrets")} hint={names.length ? t("projectBuilds.secretsWarning") : t("projectBuilds.secretsNone")}>
                {names.length > 0 && (
                  <ul>
                    {names.map((name) => (
                      <li key={name}>
                        <label className="flex cursor-pointer items-center gap-2 py-0.5 touch:py-2">
                          <input type="checkbox" checked={form.secrets.includes(name)} onChange={() => release(name)} />
                          <span className="min-w-0 font-mono [overflow-wrap:anywhere]">{name}</span>
                        </label>
                      </li>
                    ))}
                  </ul>
                )}
              </Field>
            </div>
          </details>
        </>
      )}
      <SaveRow dirty={!same(form, data)} onSave={save} />
    </div>
  );
}
