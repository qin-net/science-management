"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";

import { PasswordReset } from "@/components/PasswordReset";
import { ErrorNotice } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";

type OidcConfig = { enabled: boolean; login_url: string };

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const [sso, setSso] = useState<OidcConfig | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<OidcConfig>("/auth/oidc/config")
      .then((config) => {
        if (!cancelled) setSso(config);
      })
      .catch(() => {
        // Password login stays available when the capability probe fails.
        if (!cancelled) setSso({ enabled: false, login_url: "/api/v1/auth/oidc/start" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body: Record<string, FormDataEntryValue | null> = {
      email: form.get("email"),
      password: form.get("password"),
    };
    if (mode === "register") {
      body.display_name = form.get("display_name");
    }
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/auth/${mode}`, "POST", body);
      router.replace("/");
    } catch (failure) {
      setError(failure as ApiFailure);
      setBusy(false);
    }
  }

  return (
    <main className="panel auth-card">
      <h1>{mode === "login" ? "登录 ResearchOS" : "注册账号"}</h1>
      <form className="stack" onSubmit={submit}>
        {mode === "register" && (
          <label>
            显示名称
            <input name="display_name" required maxLength={200} autoComplete="name" />
          </label>
        )}
        <label>
          邮箱
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label>
          密码{mode === "register" && "（至少 10 位）"}
          <input
            name="password"
            type="password"
            required
            minLength={mode === "register" ? 10 : undefined}
            autoComplete={mode === "register" ? "new-password" : "current-password"}
          />
        </label>
        {error && <ErrorNotice error={error} />}
        <button className="primary" disabled={busy}>
          {mode === "login" ? "登录" : "注册"}
        </button>
      </form>
      {sso?.enabled && (
        <button
          type="button"
          onClick={() => {
            window.location.assign(sso.login_url);
          }}
        >
          使用 Keycloak 登录
        </button>
      )}
      <button
        onClick={() => {
          setMode(mode === "login" ? "register" : "login");
          setError(null);
        }}
      >
        {mode === "login" ? "没有账号？去注册" : "已有账号？去登录"}
      </button>
      <PasswordReset />
    </main>
  );
}
