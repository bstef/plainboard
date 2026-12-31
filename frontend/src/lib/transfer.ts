/** The bare upload of one form: with progress, a way to cancel, and an end in every case. No imports, so
 * that it runs in the tests; `upload.ts` puts the reasons into words. */

/** Not a byte moved for so long: the connection is dead. A slow one that still moves is never cut off. */
export const STALL_MS = 90_000;
/** Everything is sent, but no answer: longer, because a proxy may pass a buffered file on only now. */
export const ANSWER_MS = 300_000;

export type Problem = "cancelled" | "stalled" | "unanswered" | "broken" | "refused";

export class TransferError extends Error {
  problem: Problem;
  /** Of a refusal: the answer's status and, when PlainBoard itself said why, its words. */
  status: number;
  detail: string;
  constructor(problem: Problem, status = 0, detail = "") {
    super(detail || problem);
    this.problem = problem;
    this.status = status;
    this.detail = detail;
  }
}

/** Why the server turned something down, from its answer; "" when that is no answer of PlainBoard's (a proxy's page). */
export function answerDetail(body: string): string {
  try {
    const detail: unknown = JSON.parse(body)?.detail;
    return typeof detail === "string" ? detail : detail == null ? "" : JSON.stringify(detail);
  } catch {
    return "";
  }
}

export interface TransferOptions {
  signal?: AbortSignal;
  /** Bytes sent so far, of the whole body. */
  onProgress?: (loaded: number) => void;
}

export function transfer<T>(url: string, form: FormData, { signal, onProgress }: TransferOptions = {}): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    // fetch tells no upload progress.
    const xhr = new XMLHttpRequest();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const end = (settle: () => void) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", cancel);
      settle();
    };
    const giveUp = (problem: Problem) => {
      end(() => reject(new TransferError(problem)));
      xhr.abort();
    };
    const cancel = () => giveUp("cancelled");
    const within = (ms: number, problem: Problem) => {
      clearTimeout(timer);
      timer = setTimeout(() => giveUp(problem), ms);
    };
    if (signal?.aborted) return reject(new TransferError("cancelled"));
    signal?.addEventListener("abort", cancel);
    let sent = 0;
    xhr.upload.onprogress = (e) => {
      if (e.loaded <= sent) return;
      sent = e.loaded;
      within(STALL_MS, "stalled");
      onProgress?.(sent);
    };
    xhr.upload.onload = () => within(ANSWER_MS, "unanswered");
    xhr.onerror = () => end(() => reject(new TransferError("broken")));
    xhr.onload = () =>
      end(() => {
        if (xhr.status < 200 || xhr.status >= 300) return reject(new TransferError("refused", xhr.status, answerDetail(xhr.responseText)));
        try {
          resolve(JSON.parse(xhr.responseText) as T);
        } catch {
          reject(new TransferError("refused", xhr.status));
        }
      });
    xhr.open("POST", url);
    within(STALL_MS, "stalled");
    xhr.send(form);
  });
}

/** Parts the files the server takes from those over its limit (null: not known yet, the server decides). */
export function splitBySize<F extends { size: number }>(files: F[], limitMb: number | null): { fitting: F[]; tooLarge: F[] } {
  const fits = (f: F) => limitMb === null || f.size <= limitMb * 1024 * 1024;
  return { fitting: files.filter(fits), tooLarge: files.filter((f) => !fits(f)) };
}
