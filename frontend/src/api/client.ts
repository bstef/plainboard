import i18n from "../i18n";
import { pauseAutomaticSignIn } from "../lib/automaticSignIn";
import { answerDetail } from "../lib/transfer";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

type Body = Record<string, unknown> | unknown[] | FormData | undefined;

/** For an answer without a reason of its own, e.g. a proxy's error page (over HTTP/2 not even a status text). */
export const statusText = (status: number) => i18n.t(status === 413 ? "errors.tooLarge" : "errors.status", { status });

async function request<T>(method: string, path: string, body?: Body, signal?: AbortSignal): Promise<T> {
  const init: RequestInit = { method, credentials: "same-origin", headers: {}, signal };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  const resp = await fetch(`/api${path}`, init);
  if (resp.status === 401 && !path.startsWith("/auth")) {
    window.dispatchEvent(new Event("plainboard:unauthorized"));
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, answerDetail(await resp.text().catch(() => "")) || statusText(resp.status));
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: Body, signal?: AbortSignal) => request<T>("POST", path, body, signal),
  put: <T>(path: string, body?: Body) => request<T>("PUT", path, body),
  patch: <T>(path: string, body?: Body) => request<T>("PATCH", path, body),
  del: <T = void>(path: string) => request<T>("DELETE", path),
};

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** Ends this browser's session; an OIDC one also at the identity provider, which then sends the browser back to /. */
export async function signOut(): Promise<void> {
  const out = await api.post<{ end_session_url?: string } | undefined>("/auth/logout");
  pauseAutomaticSignIn();
  if (out?.end_session_url) window.location.assign(out.end_session_url);
  else window.location.reload(); // nothing of this user stays in memory
}

/** Why the last sign-in with the identity provider failed: the callback sends the browser to /?oidc_error=key. Read once. */
export const oidcError: string | null = (() => {
  const url = new URL(window.location.href);
  const key = url.searchParams.get("oidc_error");
  if (key === null) return null;
  url.searchParams.delete("oidc_error");
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
  return key;
})();
