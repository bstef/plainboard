import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { qk, useOwnNotes } from "../../api/queries";
import { Button, ErrorText, Modal, Toggle } from "../../components/ui";

/** Asks before an agent forgets its whole conversation; its own notes go only if chosen. */
export function ResetMemoryDialog({ agentId, agentName, onClose }: { agentId: number; agentName: string; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const notes = useOwnNotes(agentId).data ?? [];
  const own = notes.filter((n) => n.created_by_agent_id !== null).length; // those from the user always stay
  const [deleteNotes, setDeleteNotes] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const reset = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/agents/${agentId}/reset-memory`, { delete_notes: deleteNotes });
      qc.invalidateQueries({ queryKey: qk.conversation(agentId) });
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  // Outside the chat's header, which would clip it and hold it in its own layer.
  return createPortal(
    <Modal
      open
      onClose={onClose}
      width="max-w-lg"
      title={t("chat.resetMemoryTitle", { name: agentName })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {t("chat.resetMemoryCancel")}
          </Button>
          <Button variant="danger" loading={busy} onClick={reset}>
            {t("chat.resetMemoryConfirm")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p>{t("chat.resetMemoryText", { name: agentName })}</p>
        <p className="text-fg-2">{t("chat.resetMemoryKeeps")}</p>
        {own > 0 && (
          <div className="space-y-1.5 border-t border-line pt-3">
            <Toggle checked={deleteNotes} onChange={setDeleteNotes} label={t("chat.resetMemoryNotes", { count: own })} />
            {own < notes.length && <p className="text-fg-3">{t("chat.resetMemoryNotesHint")}</p>}
          </div>
        )}
        <ErrorText error={error} />
      </div>
    </Modal>,
    document.body,
  );
}
