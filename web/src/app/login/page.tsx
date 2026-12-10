"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";

import { PasswordReset } from "@/components/PasswordReset";
import { ErrorNotice, ThemeToggle } from "@/components/ui";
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
    <main className="auth-shell">
      <section className="auth-story" aria-hidden="true">
        <span className="eyebrow">RESEARCH WORKSPACE</span>
        <h1>
          把研究过程，
          <br />
          放进<em>一张研究桌</em>。
        </h1>
        <p>
          从检索、精读到组会与投稿，ResearchOS 让每一步都可追溯，
          让下一步始终清楚。
        </p>
        <ul className="auth-points">
          <li>文献解析、引用核对与阅读覆盖</li>
          <li>任务、组会、里程碑与长期提醒联动</li>
          <li>写作、实验与团队协作同屏展开</li>
        </ul>
      </section>

      <section className="panel auth-card">
        <div className="auth-card-head">
          <div className="auth-brand">
            <span className="auth-mark" aria-hidden="true">R</span>
            <div>
              <strong>ResearchOS</strong>
              <p className="muted small">安静、可信的科研工作台</p>
            </div>
          </div>
          <ThemeToggle />
        </div>
        <h2>{mode === "login" ? "登录" : "注册账号"}</h2>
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
      </section>
    </main>
  );
}
