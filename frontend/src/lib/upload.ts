import { useCallback, useRef, useState } from "react";
import { ApiError, statusText } from "../api/client";
import i18n from "../i18n";
import { formatBytes } from "./format";
import { splitBySize, transfer, TransferError } from "./transfer";

/** One file's way to the server, of those that go together. */
export interface UploadState {
  name: string;
  /** Which of the files, from 1. */
  index: number;
  count: number;
  /** Bytes of all files. */
  loaded: number;
  total: number;
}

export const fileName = (file: File) => file.name || "pasted.png";

const MB = 1024 * 1024;
/** Rounded up: a file just over the limit doesn't read as exactly the limit. */
const sizeText = (n: number) => (n >= MB && n < 1024 * MB ? `${(Math.ceil((n / MB) * 10) / 10).toFixed(1)} MB` : formatBytes(n));

// The server's limit per file (/api/meta); null until it is known.
let limitMb: number | null = null;
export function setUploadLimit(mb: number | undefined) {
  limitMb = mb ?? null;
}

/** The files the server will take, and what to say about the others ("" when it takes all). */
export function fittingFiles(files: Iterable<File>): { files: File[]; error: string } {
  const { fitting, tooLarge } = splitBySize(Array.from(files), limitMb);
  return { files: fitting, error: tooLarge.map((f) => i18n.t("upload.tooLarge", { name: fileName(f), size: sizeText(f.size), max: limitMb })).join(" ") };
}

export const isCancelled = (err: unknown) => err instanceof TransferError && err.problem === "cancelled";

function reason(err: TransferError, size: number): string {
  if (err.problem !== "refused") return i18n.t(`upload.${err.problem}`, { size: sizeText(size) });
  return err.detail || (err.status === 413 ? i18n.t("upload.proxyTooLarge", { size: sizeText(size) }) : statusText(err.status));
}

/** Sends one form with files. `name` stands in the error, which always says what happened. */
export async function uploadForm<T>(path: string, form: FormData, name: string, size: number, options?: { signal?: AbortSignal; onProgress?: (loaded: number) => void }): Promise<T> {
  try {
    return await transfer<T>(`/api${path}`, form, options);
  } catch (err) {
    if (!(err instanceof TransferError) || err.problem === "cancelled") throw err;
    if (err.status === 401) window.dispatchEvent(new Event("plainboard:unauthorized"));
    throw new ApiError(err.status, i18n.t("upload.failed", { name, reason: reason(err, size) }));
  }
}

// What the server already has, by file and place: after a failure only the rest is sent again.
const stored = new WeakMap<File, Map<string, unknown[]>>();

/** Uploads files one request each, so that together they don't exceed what a proxy lets through. Stops at
 * the first that fails; the error names it. `resume`: files that arrived before are not sent again, for
 * those that belong to nothing yet. `onStored` tells of each that arrived. */
export async function uploadFiles<T>(
  path: string,
  files: File[],
  { signal, onProgress, onStored, resume }: { signal?: AbortSignal; onProgress?: (state: UploadState) => void; onStored?: (file: File) => void; resume?: boolean } = {},
): Promise<T[]> {
  const { error } = fittingFiles(files);
  if (error) throw new ApiError(413, error);
  const total = files.reduce((sum, f) => sum + f.size, 0);
  const out: T[] = [];
  let before = 0;
  for (const [i, file] of files.entries()) {
    const name = fileName(file);
    // The body is a little larger than the file.
    const report = (loaded: number) => onProgress?.({ name, index: i + 1, count: files.length, loaded: before + Math.min(loaded, file.size), total });
    report(0);
    let done = resume ? (stored.get(file)?.get(path) as T[] | undefined) : undefined;
    if (!done) {
      const form = new FormData();
      form.append("files", file, name);
      done = await uploadForm<T[]>(path, form, name, file.size, { signal, onProgress: report });
      if (resume) stored.set(file, (stored.get(file) ?? new Map<string, unknown[]>()).set(path, done));
    }
    out.push(...done);
    before += file.size;
    onStored?.(file);
  }
  return out;
}

/** Uploads into something that keeps its files at once (a ticket, an idea, a doc site), with what to show meanwhile. */
export function useUpload() {
  const [progress, setProgress] = useState<UploadState | null>(null);
  const running = useRef<AbortController | null>(null);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  /** Never throws: how many arrived, and why others did not ("" also when the user cancelled). */
  const upload = useCallback((path: string, picked: Iterable<File>): Promise<{ stored: number; error: string }> => {
    const { files, error } = fittingFiles(picked);
    const run = async () => {
      if (!files.length) return { stored: 0, error };
      const control = (running.current = new AbortController());
      const arrived = new Set<File>();
      const errors = error ? [error] : [];
      try {
        await uploadFiles(path, files, { signal: control.signal, onProgress: setProgress, onStored: (f) => arrived.add(f) });
      } catch (err) {
        if (!isCancelled(err)) {
          errors.push(err instanceof Error ? err.message : String(err));
          const rest = files.filter((f) => !arrived.has(f)).slice(1);
          if (rest.length) errors.push(i18n.t("upload.rest", { names: rest.map(fileName).join(", ") }));
        }
      } finally {
        setProgress(null);
      }
      return { stored: arrived.size, error: errors.join(" ") };
    };
    const result = queue.current.then(run);
    queue.current = result;
    return result;
  }, []);
  const cancel = useCallback(() => running.current?.abort(), []);
  return { progress, upload, cancel };
}
