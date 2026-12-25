/** One card's data on the dashboard: its own endpoint, and what to do with the answer. */
export type DashboardPart = {
  key: string;
  url: () => string;
  apply: (value: unknown) => void;
  failed: (error?: unknown) => void;
};

export function part<T>(
  key: string,
  url: string | (() => string),
  apply: (value: T) => void,
  failed: (error?: unknown) => void = () => undefined,
): DashboardPart {
  return {
    key,
    url: typeof url === "string" ? () => url : url,
    apply: apply as (value: unknown) => void,
    failed,
  };
}

/** `GET /api/dashboard/refresh`: a part without `data` is unchanged, one without `hash` failed,
 * and a `pending` one takes too long to wait for. */
export type RefreshAnswer = { parts: Record<string, { hash?: string; data?: unknown; pending?: boolean }> };

type GetJson = (url: string, init?: RequestInit) => Promise<unknown>;

const REFRESH_TIMEOUT_MS = 20_000;

/**
 * Returns the function that refreshes the dashboard. The first call asks every endpoint by itself,
 * so each card fills as soon as it can. Later calls send one request with the hashes of what is on
 * screen and get back only the parts that changed. If that request fails, or the server is older,
 * the endpoints are asked one by one, which also decides whether EMS is unreachable.
 */
export function dashboardRefresh(
  parts: DashboardPart[],
  { getJson, day, alive }: { getJson: GetJson; day: () => string; alive: () => boolean },
): () => Promise<void> {
  const shown = new Map<string, { hash: string; data: unknown }>();
  const waiting = new Set<string>(); // slow parts, asked at their own endpoint
  let first = true;
  let bundled = true;
  let busy = false;

  function ask(p: DashboardPart) {
    return getJson(p.url())
      .then((value) => { if (alive()) p.apply(value); })
      .catch((error) => { if (alive()) p.failed(error); });
  }
  const askEach = () => { for (const p of parts) void ask(p); };

  return async () => {
    if (first || !bundled) {
      first = false;
      askEach();
      return;
    }
    if (busy) return;
    busy = true;
    const have = [
      ...[...shown].filter(([key]) => !waiting.has(key)).map(([key, value]) => `${key}:${value.hash}`),
      ...[...waiting].map((key) => `${key}:wait`),
    ].join(",");
    let answer: RefreshAnswer;
    try {
      answer = await getJson(
        `/api/dashboard/refresh?day=${day()}&have=${encodeURIComponent(have)}`,
        { signal: AbortSignal.timeout(REFRESH_TIMEOUT_MS) },
      ) as RefreshAnswer;
      if (typeof answer?.parts !== "object") throw new Error("unexpected answer");
    } catch (error) {
      if (!alive()) return;
      if (/HTTP 40[45]/.test(String(error))) bundled = false;
      askEach();
      return;
    } finally {
      busy = false;
    }
    if (!alive()) return;
    for (const p of parts) {
      const got = answer.parts[p.key];
      if (got?.pending) {
        if (!waiting.has(p.key)) {
          waiting.add(p.key);
          void ask(p).finally(() => waiting.delete(p.key));
        }
        continue;
      }
      if (got?.hash && "data" in got) shown.set(p.key, { hash: got.hash, data: got.data });
      const value = got?.hash ? shown.get(p.key) : undefined;
      if (value) {
        // Also when unchanged: "last updated" moves on and a skipped update is made up for.
        p.apply(value.data);
      } else {
        shown.delete(p.key);
        p.failed();
      }
    }
  };
}
