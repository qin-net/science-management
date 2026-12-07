"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiFailure } from "@/lib/api";

const POLL_MS = 2000;

export type Resource<T> = {
  data: T | null;
  error: ApiFailure | null;
  loading: boolean;
  reload: () => Promise<void>;
};

/**
 * Loads data and sends the user to /login when the session is gone. `pollWhile` keeps
 * refreshing only while it returns true, so idle pages do not hit the API.
 */
export function useResource<T>(
  load: (signal: AbortSignal) => Promise<T>,
  key: string,
  pollWhile?: (data: T) => boolean,
): Resource<T> {
  const router = useRouter();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [loading, setLoading] = useState(true);
  const loadRef = useRef(load);
  const pollRef = useRef(pollWhile);
  loadRef.current = load;
  pollRef.current = pollWhile;
  const abortRef = useRef<AbortController | null>(null);

  // Every reload gets a generation number. A response is applied only when it still belongs to
  // the latest request, so a slow older fetch (previous PDF version, language or page) cannot
  // overwrite the current one after the key changes.
  const generation = useRef(0);
  const keyRef = useRef(key);
  keyRef.current = key;

  const reload = useCallback(async () => {
    const id = generation.current + 1;
    generation.current = id;
    const requestedKey = keyRef.current;
    const isCurrent = () => id === generation.current && requestedKey === keyRef.current;
    // Cancel the previous fetch so a long multi-page load stops issuing requests as soon as
    // the key changes or the component unmounts.
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const next = await loadRef.current(controller.signal);
      if (!isCurrent()) return;
      setData(next);
      setError(null);
    } catch (failure) {
      if (controller.signal.aborted || !isCurrent()) return;
      if (failure instanceof DOMException && failure.name === "AbortError") return;
      if (failure instanceof ApiFailure && failure.status === 401) {
        router.replace("/login");
        return;
      }
      setError(failure instanceof ApiFailure ? failure : new ApiFailure(0, "unknown", String(failure)));
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    generation.current += 1; // invalidate anything already in flight for the previous key
    setData(null);
    setLoading(true);
    void reload();
  }, [key, reload]);

  useEffect(() => () => {
    generation.current += 1; // unmounted; late responses must not touch state
    abortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (data === null || !pollRef.current?.(data)) {
      return;
    }
    const timer = setTimeout(() => void reload(), POLL_MS);
    return () => clearTimeout(timer);
  }, [data, reload]);

  return { data, error, loading, reload };
}
