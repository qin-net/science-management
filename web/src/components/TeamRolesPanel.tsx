"use client";

// TEAM-02/TEAM-03: research roles, fine-grained capabilities, external expiry and
// workspace shared-literature views. Server-side authorization is authoritative; this
// panel only hides actions the caller cannot perform.

import { useEffect, useState, type FormEvent } from "react";

import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  Capability,
  Member,
  PapersPage,
  ResearchRole,
  SharedLiteratureItem,
  SharedLiteratureList,
  SharedLiteraturePage,
  Workspace,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";
import { ErrorNotice, Loading } from "@/components/ui";

const ROLE_LABELS: Record<ResearchRole, string> = {
  student: "学生",
  advisor: "导师",
  admin: "管理员",
  owner: "负责人",
  external: "外部协作者",
};

const CAPABILITY_LABELS: Record<Capability, string> = {
  view: "查看",
  edit: "编辑",
  run: "运行",
  share: "分享",
  manage: "管理",
};

const ROLE_DEFAULTS: Record<ResearchRole, Capability[]> = {
  student: ["view", "edit", "run"],
  advisor: ["view", "edit", "run", "share", "manage"],
  admin: ["view", "edit", "run", "share", "manage"],
  owner: ["view", "edit", "run", "share", "manage"],
  external: ["view"],
};

const GRANTABLE: Record<ResearchRole, Capability[]> = {
  student: ["view", "edit", "run"],
  advisor: ["view", "edit", "run", "share", "manage"],
  admin: ["view", "edit", "run", "share", "manage"],
  owner: ["view", "edit", "run", "share", "manage"],
  external: ["view", "edit", "run"],
};

function toLocalInput(iso: string | null): string {
  if (!iso) {
    return "";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

function expiryPayload(value: string): string | null {
  return value ? new Date(value).toISOString() : null;
}

function MemberRow({
  workspace,
  member,
  privileged,
  advisor,
  onSaved,
  onError,
}: {
  workspace: Workspace;
  member: Member;
  privileged: boolean;
  advisor: boolean;
  onSaved: () => Promise<void>;
  onError: (failure: ApiFailure) => void;
}) {
  const [role, setRole] = useState<ResearchRole>(member.research_role);
  const [capabilities, setCapabilities] = useState<Capability[]>(member.capabilities);
  const [expiry, setExpiry] = useState(toLocalInput(member.expires_at));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setRole(member.research_role);
    setCapabilities(member.capabilities);
    setExpiry(toLocalInput(member.expires_at));
  }, [member]);

  const mayEditRow =
    (privileged || (advisor && member.research_role === "student")) &&
    workspace.role !== "viewer";
  const roleOptions: ResearchRole[] = privileged
    ? workspace.role === "owner"
      ? ["student", "advisor", "admin", "owner", "external"]
      : ["student", "advisor", "admin", "external"]
    : ["student"];

  function chooseRole(next: ResearchRole) {
    setRole(next);
    setCapabilities([...ROLE_DEFAULTS[next]]);
    if (next !== "external") {
      setExpiry("");
    }
  }

  function toggle(capability: Capability) {
    setCapabilities((current) =>
      current.includes(capability)
        ? current.filter((item) => item !== capability)
        : [...current, capability],
    );
  }

  async function save() {
    setSaving(true);
    try {
      await sendJson(`/workspaces/${workspace.id}/members/${member.user_id}`, "PATCH", {
        research_role: role,
        capabilities,
        expires_at: expiryPayload(expiry),
      });
      await onSaved();
    } catch (failure) {
      onError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    setSaving(true);
    try {
      await sendJson(
        `/workspaces/${workspace.id}/members/${member.user_id}`,
        "DELETE",
      );
      await onSaved();
    } catch (failure) {
      onError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="list-item" data-testid="team-member-row">
      <div className="row-between">
        <strong>{member.display_name}</strong>
        <span className="muted small">{member.email}</span>
      </div>
      {mayEditRow ? (
        <div className="stack">
          <label>
            科研角色
            <select
              name="team_research_role"
              value={role}
              disabled={saving}
              onChange={(event) => chooseRole(event.target.value as ResearchRole)}
            >
              {roleOptions.map((option) => (
                <option key={option} value={option}>
                  {ROLE_LABELS[option]}
                </option>
              ))}
            </select>
          </label>
          <fieldset className="stack">
            <legend className="muted small">细粒度权限</legend>
            {GRANTABLE[role].map((capability) => (
              <label key={capability}>
                <input
                  type="checkbox"
                  name={`team_capability_${capability}`}
                  checked={capabilities.includes(capability)}
                  disabled={saving || role === "owner"}
                  onChange={() => toggle(capability)}
                />
                {CAPABILITY_LABELS[capability]}
              </label>
            ))}
          </fieldset>
          {role === "external" && (
            <label>
              有效期（UTC 保存，到期即刻失效）
              <input
                type="datetime-local"
                name="team_expires_at"
                value={expiry}
                required
                disabled={saving}
                onChange={(event) => setExpiry(event.target.value)}
              />
            </label>
          )}
          <div className="row">
            <button type="button" className="primary" disabled={saving} onClick={() => void save()}>
              保存角色
            </button>
            <button type="button" className="danger" disabled={saving} onClick={() => void remove()}>
              移除协作成员
            </button>
          </div>
        </div>
      ) : (
        <div className="row">
          <span>{ROLE_LABELS[member.research_role]}</span>
          {member.capabilities.map((capability) => (
            <span className="badge queued" key={capability}>
              {CAPABILITY_LABELS[capability]}
            </span>
          ))}
          {member.expires_at && (
            <span className="muted small">
              有效期至 {new Date(member.expires_at).toLocaleString("zh-CN", { hour12: false })}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

function AddMember({
  workspace,
  privileged,
  advisor,
  onSaved,
  onError,
}: {
  workspace: Workspace;
  privileged: boolean;
  advisor: boolean;
  onSaved: () => Promise<void>;
  onError: (failure: ApiFailure) => void;
}) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<ResearchRole>("student");
  const [capabilities, setCapabilities] = useState<Capability[]>([...ROLE_DEFAULTS.student]);
  const [expiry, setExpiry] = useState("");
  const [saving, setSaving] = useState(false);

  const roleOptions: ResearchRole[] = privileged
    ? workspace.role === "owner"
      ? ["student", "advisor", "admin", "owner", "external"]
      : ["student", "advisor", "admin", "external"]
    : ["student"];

  function chooseRole(next: ResearchRole) {
    setRole(next);
    setCapabilities([...ROLE_DEFAULTS[next]]);
    if (next !== "external") {
      setExpiry("");
    }
  }

  function toggle(capability: Capability) {
    setCapabilities((current) =>
      current.includes(capability)
        ? current.filter((item) => item !== capability)
        : [...current, capability],
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    try {
      await sendJson(`/workspaces/${workspace.id}/members`, "POST", {
        email,
        research_role: role,
        capabilities,
        expires_at: role === "external" ? expiryPayload(expiry) : null,
      });
      setEmail("");
      await onSaved();
    } catch (failure) {
      onError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  if (!privileged && !advisor) {
    return null;
  }
  return (
    <form className="stack" onSubmit={submit}>
      <h3>添加协作成员</h3>
      <label>
        添加协作成员（邮箱）
        <input
          name="team_member_email"
          type="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </label>
      <label>
        科研角色
        <select
          name="team_add_role"
          value={role}
          onChange={(event) => chooseRole(event.target.value as ResearchRole)}
        >
          {roleOptions.map((option) => (
            <option key={option} value={option}>
              {ROLE_LABELS[option]}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="stack">
        <legend className="muted small">细粒度权限</legend>
        {GRANTABLE[role].map((capability) => (
          <label key={capability}>
            <input
              type="checkbox"
              name={`team_add_capability_${capability}`}
              checked={capabilities.includes(capability)}
              onChange={() => toggle(capability)}
            />
            {CAPABILITY_LABELS[capability]}
          </label>
        ))}
      </fieldset>
      {role === "external" && (
        <label>
          有效期（必填）
          <input
            type="datetime-local"
            name="team_add_expiry"
            required
            value={expiry}
            onChange={(event) => setExpiry(event.target.value)}
          />
        </label>
      )}
      <div>
        <button className="primary" disabled={saving}>
          添加协作成员
        </button>
      </div>
    </form>
  );
}

export function TeamRolesPanel({
  workspace,
  project,
}: {
  workspace: Workspace;
  project: { id: string };
}) {
  const members = useResource(
    () => api<Member[]>(`/workspaces/${workspace.id}/members`),
    `${workspace.id}:team-roles`,
  );
  const lists = useResource(
    () => api<SharedLiteratureList[]>(`/workspaces/${workspace.id}/shared-literature`),
    `${workspace.id}:shared-literature`,
  );
  const papers = useResource(
    () => api<PapersPage>(`/projects/${project.id}/papers?limit=200`),
    `${project.id}:shared-papers`,
  );
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [items, setItems] = useState<SharedLiteratureItem[] | null>(null);
  const [itemsError, setItemsError] = useState<ApiFailure | null>(null);
  const [paperId, setPaperId] = useState("");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);

  const capabilities = workspace.capabilities ?? [];
  const privileged = workspace.role === "owner" || workspace.role === "admin";
  const advisor = workspace.research_role === "advisor";
  const canManage = capabilities.includes("manage") && (privileged || advisor);
  const canShare = capabilities.includes("share");
  const canEdit = capabilities.includes("edit");

  async function refresh() {
    setError(null);
    await Promise.all([members.reload(), lists.reload()]);
    if (openId) {
      await loadItems(openId);
    }
  }

  async function loadItems(listId: string) {
    setItemsError(null);
    setItems(null);
    setQuery("");
    try {
      const page = await api<SharedLiteraturePage>(
        `/workspaces/${workspace.id}/shared-literature/${listId}?limit=100`,
      );
      setItems(page.items);
    } catch (failure) {
      setItemsError(failure as ApiFailure);
    }
  }

  useEffect(() => {
    if (openId) {
      void loadItems(openId);
    }
  }, [openId]);

  async function createList(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice(null);
    try {
      await sendJson(`/workspaces/${workspace.id}/shared-literature`, "POST", {
        name,
        description: "",
      });
      setName("");
      setNotice("共享视图已创建");
      await lists.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  async function addPaper(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!openId || !paperId) {
      return;
    }
    setItemsError(null);
    try {
      await sendJson(
        `/workspaces/${workspace.id}/shared-literature/${openId}/items`,
        "POST",
        { paper_id: paperId },
      );
      setPaperId("");
      setNotice("已加入共享视图");
      await loadItems(openId);
      await lists.reload();
    } catch (failure) {
      setItemsError(failure as ApiFailure);
    }
  }

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!openId || !query.trim()) {
      return;
    }
    setSearching(true);
    setItemsError(null);
    try {
      const page = await api<SharedLiteraturePage>(
        `/workspaces/${workspace.id}/shared-literature/${openId}/search?q=${encodeURIComponent(
          query.trim(),
        )}`,
      );
      setItems(page.items);
    } catch (failure) {
      setItemsError(failure as ApiFailure);
    } finally {
      setSearching(false);
    }
  }

  return (
    <section className="panel" data-testid="team-roles-panel">
      <h2>团队角色与共享文献</h2>
      <p className="muted small">
        工作区一级的科研授权：角色决定默认权限，细粒度权限可由负责人或管理员收紧。
        外部协作者必须设置有效期，到期后服务端立即拒绝访问。
      </p>
      {members.loading && <Loading label="正在加载成员…" />}
      {members.error && <ErrorNotice error={members.error} onRetry={members.reload} />}
      {error && <ErrorNotice error={error} />}
      {notice && <p className="muted small">{notice}</p>}
      {members.data && members.data.length === 0 && (
        <div className="empty">还没有可显示的成员。</div>
      )}
      <div className="stack">
        {members.data?.map((member) => (
          <MemberRow
            key={member.user_id}
            workspace={workspace}
            member={member}
            privileged={privileged}
            advisor={advisor}
            onSaved={refresh}
            onError={setError}
          />
        ))}
      </div>
      {canManage && (
        <AddMember
          workspace={workspace}
          privileged={privileged}
          advisor={advisor}
          onSaved={refresh}
          onError={setError}
        />
      )}

      <h3>共享文献视图</h3>
      <p className="muted small">
        共享的是现有文献的授权引用，不复制原文；搜索只返回该视图内且仍有权阅读的文献。
      </p>
      {lists.loading && <Loading label="正在加载共享视图…" />}
      {lists.error && <ErrorNotice error={lists.error} onRetry={lists.reload} />}
      {lists.data && lists.data.length === 0 && (
        <div className="empty">还没有共享文献视图。</div>
      )}
      <div className="stack">
        {lists.data?.map((list) => (
          <div className="list-item" key={list.id} data-testid="shared-list-row">
            <div className="row-between">
              <strong>{list.name}</strong>
              <span className="muted small">{list.item_count} 篇</span>
            </div>
            <div className="row">
              <button
                type="button"
                onClick={() => setOpenId(openId === list.id ? null : list.id)}
              >
                {openId === list.id ? "收起文献" : "查看文献"}
              </button>
            </div>
            {openId === list.id && (
              <div className="stack">
                <form className="row" onSubmit={search}>
                  <label>
                    共享视图内搜索
                    <input
                      name="team_shared_search"
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                  </label>
                  <button disabled={searching}>{searching ? "搜索中…" : "搜索"}</button>
                </form>
                {itemsError && <ErrorNotice error={itemsError} onRetry={() => void loadItems(list.id)} />}
                {items === null && !itemsError && <Loading label="正在加载共享文献…" />}
                {items?.length === 0 && (
                  <div className="empty">该共享视图还没有匹配的文献。</div>
                )}
                <div className="stack">
                  {items?.map((item) => (
                    <div className="row-between" key={item.paper_id} data-testid="shared-paper">
                      <span>{item.title ?? item.doi ?? item.arxiv_id ?? item.paper_id}</span>
                      <span className="muted small">{item.year ?? ""}</span>
                    </div>
                  ))}
                </div>
                {canShare && canEdit && (
                  <form className="row" onSubmit={addPaper}>
                    <label>
                      项目文献
                      <select
                        name="team_shared_paper"
                        value={paperId}
                        onChange={(event) => setPaperId(event.target.value)}
                      >
                        <option value="">选择文献</option>
                        {papers.data?.items.map((paper) => (
                          <option key={paper.id} value={paper.id}>
                            {paper.title ?? paper.doi ?? paper.arxiv_id ?? paper.id}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button disabled={!paperId}>加入共享视图</button>
                  </form>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
      {canShare && (
        <form className="stack" onSubmit={createList}>
          <label>
            共享视图名称
            <input
              name="team_shared_name"
              required
              maxLength={200}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <div>
            <button className="primary">创建共享视图</button>
          </div>
        </form>
      )}
    </section>
  );
}
