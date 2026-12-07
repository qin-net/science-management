"use client";

// AUDIT-11 account recovery. The request endpoint answers 202 for every address, so this
// component deliberately says the same thing whether or not an account exists. The token is
// read from the reset link and is never rendered back to the page.

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";

export function PasswordReset() {
  const [token, setToken] = useState<string | null>(null);
  const [requested, setRequested] = useState(false);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    const value = new URLSearchParams(window.location.search).get("reset_token");
    if (value) setToken(value);
  }, []);

  async function requestLink(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = String(new FormData(event.currentTarget).get("reset_email") ?? "");
    setBusy(true);
    setError(null);
    try {
      await sendJson<{ status: string }>("/auth/password-reset/request", "POST", { email });
      setRequested(true);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function confirmReset(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = String(new FormData(event.currentTarget).get("new_password") ?? "");
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson<{ status: string }>("/auth/password-reset/confirm", "POST", {
        token,
        new_password: password,
      });
      setDone(true);
      setToken(null);
      // Remove the token from the address bar after it has been consumed.
      window.history.replaceState(null, "", window.location.pathname);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack" data-testid="password-reset">
      <h2>账号恢复</h2>
      {done ? (
        <p className="notice info" data-testid="password-reset-done">
          密码已更新，所有旧的登录会话已失效。请使用新密码登录。
        </p>
      ) : token ? (
        <form className="stack" onSubmit={confirmReset}>
          <p className="muted small">重置链接在 30 分钟内有效，且只能使用一次。</p>
          <label>
            新密码（至少 10 位）
            <input
              name="new_password"
              type="password"
              required
              minLength={10}
              maxLength={200}
              autoComplete="new-password"
            />
          </label>
          <button className="primary" disabled={busy}>
            {busy ? "正在重置…" : "设置新密码"}
          </button>
        </form>
      ) : (
        <form className="stack" onSubmit={requestLink}>
          <p className="muted small">
            输入账号邮箱。若该邮箱存在，我们会发送一个 30 分钟内有效的重置链接。
          </p>
          <label>
            登录账号
            <input name="reset_email" type="email" required autoComplete="email" />
          </label>
          <button disabled={busy}>{busy ? "正在提交…" : "发送重置链接"}</button>
          {requested && (
            <p className="notice info small" data-testid="password-reset-requested">
              如果该邮箱存在，我们已发送重置链接。请检查邮箱（服务器未配置邮件时会静默跳过）。
            </p>
          )}
        </form>
      )}
      {error && <ErrorNotice error={error} />}
    </section>
  );
}
