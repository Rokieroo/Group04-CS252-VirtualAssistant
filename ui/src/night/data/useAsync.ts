import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/backend";

/**
 * Load something once its inputs are ready. `deps` re-run it; `reload()` runs it again.
 * Late replies from an earlier run are dropped.
 */
export function useAsync<T>(fn: (() => Promise<T>) | null, deps: unknown[]) {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(fn));
  const run = useRef(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const load = useCallback(() => {
    const f = fnRef.current;
    const id = ++run.current;
    if (!f) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    f().then(
      (v) => {
        if (id !== run.current) return;
        setData(v);
        setLoading(false);
      },
      (e: unknown) => {
        if (id !== run.current) return;
        setError(errorMessage(e, "Something went wrong."));
        setLoading(false);
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(load, [load]);
  return { data, error, loading, reload: load, setData };
}
