import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiError } from "./api/client";
import type { Me } from "./api/types";

export const SessionContext = createContext<{ me: Me | null; notify: (message: string, bad?: boolean) => void }>({
  me: null, notify: () => undefined,
});
export const useSession = () => useContext(SessionContext);

/** Load data; re-poll while `shouldPoll(data)` is true (workflow executing). */
export function useResource<T>(load: () => Promise<T>, deps: unknown[], shouldPoll?: (data: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;

  const reload = useCallback(async () => {
    try {
      const next = await loadRef.current();
      setData(next);
      setError(null);
      return next;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      return null;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      const next = await reload();
      if (!cancelled && next && shouldPoll?.(next)) timer = setTimeout(tick, 2500);
    };
    tick();
    return () => { cancelled = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, error, reload, setData };
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
