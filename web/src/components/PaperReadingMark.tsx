"use client";

import { useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { VersionReadingState } from "@/lib/types";
import { useResource } from "@/lib/useResource";

export function PaperReadingMark({
  base,
  canMark,
}: {
  base: string;
  canMark: boolean;
}) {
  const url = `${base}/reading`;
  const reading = useResource(() => api<VersionReadingState>(url), url);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<ApiFailure | null>(null);
  const mark = reading.data;

  async function toggle() {
    if (!mark || !canMark || saving || reading.error) return;
    setSaving(true);
    setSaveError(null);
    try {
      await sendJson<VersionReadingState>(url, "PUT", { read: !mark.read });
      await reading.reload();
    } catch (failure) {
      setSaveError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="stack" aria-label="个人阅读" data-testid="paper-reading-mark">
      <h2>个人阅读</h2>
      {reading.loading && <Loading />}
      {reading.error && <ErrorNotice error={reading.error} onRetry={reading.reload} />}
      {saveError && <ErrorNotice error={saveError} />}
      {mark && !reading.error && (
        <>
          <span className="muted small" aria-live="polite">
            {mark.read_at ? (
              <>读过 · <time dateTime={mark.read_at}>{formatTime(mark.read_at)}</time></>
            ) : "未标记读过"}
          </span>
          {canMark && (
            <button type="button" disabled={saving} onClick={() => void toggle()}>
              {saving ? "保存中…" : mark.read ? "取消已读标记" : "标记读过"}
            </button>
          )}
        </>
      )}
    </section>
  );
}
