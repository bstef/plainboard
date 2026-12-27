import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { qk, useCollabSettings, useIssueSources } from "../../api/queries";
import type { CollabSettings } from "../../api/types";
import { SaveRow } from "../../components/SettingsLayout";
import { ErrorText, Field, Input, Segmented, Select, Toggle } from "../../components/ui";

const PUBLISH = ["approval", "manager"] as const;

/** Releasing tickets for others as GitHub issues (#326): off by default; members only read it. */
export function CollabSettingsEditor({ projectId, isOwner }: { projectId: number; isOwner: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const stored = useCollabSettings(projectId);
  const sources = useIssueSources(projectId);
  const [form, setForm] = useState<CollabSettings | null>(null);
  const [days, setDays] = useState("");
  useEffect(() => {
    if (stored.data && !form) {
      setForm(stored.data);
      setDays(String(stored.data.days));
    }
  }, [stored.data, form]);
  if (!stored.data || !form || !sources.data) return <ErrorText error={stored.error ?? sources.error} />;

  const github = sources.data.filter((s) => s.kind === "github");
  const nameOf = (id: number | null) => github.find((s) => s.id === id)?.name ?? t("collabSettings.noneChosen");

  if (!isOwner) {
    const s = stored.data;
    return (
      <dl data-part="collab-settings" className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        <dt className="text-fg-3">{t("collabSettings.label")}</dt>
        <dd>{t(s.enabled ? "collabSettings.on" : "collabSettings.off")}</dd>
        {s.enabled && (
          <>
            <dt className="text-fg-3">{t("collabSettings.source")}</dt>
            <dd className="min-w-0 break-words">{nameOf(s.source_id)}</dd>
            <dt className="text-fg-3">{t("collabSettings.publish")}</dt>
            <dd className="min-w-0 break-words">{t(`collabSettings.publishAs.${s.publish}`)}</dd>
            <dt className="text-fg-3">{t("collabSettings.days")}</dt>
            <dd>{s.days}</dd>
          </>
        )}
      </dl>
    );
  }

  // The only choice there is needs no choosing.
  const source = github.find((s) => s.id === form.source_id) ?? (github.length === 1 ? github[0] : undefined);
  const wanted: CollabSettings = { ...form, source_id: source?.id ?? null, days: Math.min(365, Math.max(1, Math.round(Number(days)) || stored.data.days)) };
  const dirty = form.enabled ? JSON.stringify(wanted) !== JSON.stringify(stored.data) : stored.data.enabled;
  const save = async () => {
    const saved = await api.put<CollabSettings>(`/projects/${projectId}/collab-settings`, form.enabled ? { ...wanted } : { enabled: false });
    qc.setQueryData([...qk.issues(projectId), "collab-settings"], saved);
    setForm(saved);
    setDays(String(saved.days));
    void qc.invalidateQueries({ queryKey: qk.issues(projectId) });
  };
  return (
    <div data-part="collab-settings" className="space-y-4">
      <div className="space-y-1">
        <Toggle checked={form.enabled} disabled={!form.enabled && github.length === 0} onChange={(enabled) => setForm({ ...form, enabled })} label={t("collabSettings.enabled")} />
        <p className="text-fg-3">{t(github.length === 0 ? "collabSettings.noSource" : "collabSettings.enabledHint")}</p>
      </div>
      {form.enabled && (
        <>
          <Field label={t("collabSettings.source")} hint={t("collabSettings.sourceHint")}>
            <Select value={source ? String(source.id) : ""} onChange={(e) => setForm({ ...form, source_id: Number(e.target.value) || null })} className="w-full sm:w-80">
              {!source && <option value="">{t("collabSettings.choose")}</option>}
              {github.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          </Field>
          {source && !source.enabled && <p className="text-you-fg">{t("collabSettings.sourceOff")}</p>}
          <Field group label={t("collabSettings.publish")} hint={t(`collabSettings.publishHint.${form.publish}`)}>
            <div className="scroll-thin overflow-x-auto">
              <Segmented
                aria-label={t("collabSettings.publish")}
                value={form.publish}
                onChange={(publish) => setForm({ ...form, publish })}
                options={PUBLISH.map((p) => ({ value: p, label: t(`collabSettings.publishAs.${p}`) }))}
              />
            </div>
          </Field>
          <Field label={t("collabSettings.days")} hint={t("collabSettings.daysHint")}>
            <Input type="number" min={1} max={365} className="w-28" value={days} onChange={(e) => setDays(e.target.value)} />
          </Field>
          <Field group label={t("collabSettings.know")}>
            <ul className="list-disc space-y-1 pl-5 text-fg-2">
              {(["pulls", "token", "check", "answers"] as const).map((k) => (
                <li key={k}>{t(`collabSettings.knows.${k}`)}</li>
              ))}
            </ul>
          </Field>
        </>
      )}
      <SaveRow dirty={dirty} onSave={save} />
    </div>
  );
}
