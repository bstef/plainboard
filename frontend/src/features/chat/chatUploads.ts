import { useSyncExternalStore } from "react";
import { errorMessage } from "../../api/client";
import type { Attachment } from "../../api/types";
import { isCancelled, uploadFiles, type UploadState } from "../../lib/upload";

/** A chat message whose files are still being uploaded, one per agent. Kept outside the view: switching
 * agents or views neither stops it nor loses it. What failed or was cancelled waits here until the
 * agent's field takes text and files back (`takeBack`). */

interface Pending {
  text: string;
  files: File[];
}
interface State {
  uploading: (Pending & { progress: UploadState | null }) | null;
  back: (Pending & { error: string }) | null;
}

const warn = (e: BeforeUnloadEvent) => e.preventDefault();
let active = 0;
/** A reload would lose the message: the browser asks first. */
function guardUnload(change: 1 | -1) {
  active += change;
  if (active === 1 && change === 1) window.addEventListener("beforeunload", warn);
  if (active === 0) window.removeEventListener("beforeunload", warn);
}

class ChatUploads {
  private state: State = { uploading: null, back: null };
  private control: AbortController | null = null;
  private listeners = new Set<() => void>();

  constructor(private agentId: number) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  snapshot = () => this.state;

  /** Uploads the files; `done` sends the message with them. */
  async start(text: string, files: File[], done: (ids: number[]) => void) {
    if (this.state.uploading) return;
    const control = (this.control = new AbortController());
    this.set({ uploading: { text, files, progress: null } });
    guardUnload(1);
    try {
      const stored = await uploadFiles<Attachment>(`/agents/${this.agentId}/attachments`, files, {
        signal: control.signal,
        resume: true,
        onProgress: (progress) => this.set({ uploading: { text, files, progress } }),
      });
      done(stored.map((a) => a.id));
      this.set({ uploading: null });
    } catch (err) {
      this.set({ uploading: null, back: { text, files, error: isCancelled(err) ? "" : errorMessage(err) } });
    } finally {
      guardUnload(-1);
    }
  }

  cancel = () => this.control?.abort();

  takeBack() {
    const { back } = this.state;
    if (back) this.set({ back: null });
    return back;
  }

  private set(change: Partial<State>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach((l) => l());
  }
}

const all = new Map<string, ChatUploads>();

export function useChatUploads(userId: number, agentId: number) {
  const key = `${userId}:${agentId}`;
  let uploads = all.get(key);
  if (!uploads) {
    uploads = new ChatUploads(agentId);
    all.set(key, uploads);
  }
  const { uploading, back } = useSyncExternalStore(uploads.subscribe, uploads.snapshot);
  return { uploads, uploading, back };
}
