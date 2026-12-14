import * as Y from "yjs";

/** What the client is actually using; the UI must show this instead of guessing. */
export type CollabTransport = "connecting" | "websocket" | "polling" | "offline";

export type CollabParticipant = {
  id: string;
  name: string;
  color: string;
  seenAt: number;
};

type WireEvent = {
  seq: number;
  kind: "update" | "awareness";
  actor_id?: string;
  actor_name?: string;
  actor?: { id: string; name: string };
  data: string;
  created_at: string;
};

type WireMessage = {
  type?: string;
  transport?: string;
  events?: WireEvent[];
  cursor?: number;
  truncated?: boolean;
  has_more?: boolean;
  can_write?: boolean;
  seq?: number;
  kind?: "update" | "awareness";
  data?: string;
  actor?: { id: string; name: string };
  event?: string;
  code?: string;
};

const POLL_MS = 3000;
const WS_TIMEOUT_MS = 2500;
const MAX_QUEUE = 100;

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk));
  }
  return btoa(binary);
}

function base64ToBytes(value: string): Uint8Array {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

function colorFor(id: string): string {
  let hash = 0;
  for (const char of id) hash = (hash * 31 + char.charCodeAt(0)) | 0;
  const palette = ["#2563eb", "#059669", "#b45309", "#7c3aed", "#be123c", "#0e7490"];
  return palette[Math.abs(hash) % palette.length];
}

/**
 * A minimal Yjs transport: Yjs owns the CRDT and update encoding, while this class only moves
 * opaque updates over WebSocket, falling back to the persisted polling feed when WS is absent.
 */
export class CollabSession {
  readonly doc = new Y.Doc();
  status: CollabTransport = "connecting";
  error: string | null = null;
  canWrite = false;
  cursor = 0;
  participants: CollabParticipant[] = [];

  private readonly basePath: string;
  private readonly displayName: string;
  private readonly clientId: string;
  private readonly remoteOrigin = Symbol("remote-yjs");
  private readonly listeners = new Set<() => void>();
  private queue: Uint8Array[] = [];
  private ws: WebSocket | null = null;
  private pollTimer: number | null = null;
  private stopped = false;
  private awarenessSent = false;

  constructor(basePath: string, displayName: string, clientId: string) {
    this.basePath = basePath;
    this.displayName = displayName;
    this.clientId = clientId;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  start(): void {
    this.doc.on("update", this.onLocalUpdate);
    this.status = "connecting";
    this.emit();
    this.connectWebSocket();
  }

  destroy(): void {
    this.stopped = true;
    this.doc.off("update", this.onLocalUpdate);
    if (this.pollTimer !== null) window.clearInterval(this.pollTimer);
    this.pollTimer = null;
    if (this.ws) {
      this.ws.onclose = null;
      this.ws.onerror = null;
      this.ws.onmessage = null;
      try {
        this.ws.close();
      } catch {
        // The socket may already be closed.
      }
      this.ws = null;
    }
    this.listeners.clear();
  }

  /** The whole current document, encoded by Yjs, for the snapshot endpoint. */
  snapshot(): string {
    return bytesToBase64(Y.encodeStateAsUpdate(this.doc));
  }

  /** Merge a saved Yjs update into the live doc and push the merged state to peers. */
  applySnapshot(data: string): void {
    try {
      Y.applyUpdate(this.doc, base64ToBytes(data), this.remoteOrigin);
    } catch {
      this.error = "快照不是有效的 Yjs 更新";
      this.emit();
      return;
    }
    this.enqueue(Y.encodeStateAsUpdate(this.doc));
    void this.flush();
    this.emit();
  }

  private onLocalUpdate = (update: Uint8Array, origin: unknown): void => {
    if (origin === this.remoteOrigin) return;
    this.enqueue(update);
    void this.flush();
    this.emit();
  };

  private enqueue(update: Uint8Array): void {
    this.queue.push(update);
    if (this.queue.length > MAX_QUEUE) this.queue.shift();
  }

  private setStatus(status: CollabTransport): void {
    if (this.status === status) return;
    this.status = status;
    this.emit();
  }

  private emit(): void {
    for (const listener of this.listeners) listener();
  }

  private connectWebSocket(): void {
    if (this.stopped || typeof window === "undefined") return;
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const url = `${protocol}://${window.location.host}/api/v1${this.basePath}/ws`;
    let socket: WebSocket;
    try {
      socket = new WebSocket(url);
    } catch {
      this.fallback();
      return;
    }
    this.ws = socket;
    const timer = window.setTimeout(() => {
      if (socket.readyState !== WebSocket.OPEN) {
        try {
          socket.close();
        } catch {
          // Already closing.
        }
        if (this.ws === socket) this.fallback();
      }
    }, WS_TIMEOUT_MS);
    socket.onopen = () => {
      window.clearTimeout(timer);
      this.setStatus("websocket");
      socket.send(JSON.stringify({ type: "sync", after: this.cursor }));
      void this.flush();
      this.sendAwareness();
    };
    socket.onmessage = (event) => {
      if (typeof event.data !== "string") return;
      this.handleMessage(event.data);
    };
    socket.onerror = () => window.clearTimeout(timer);
    socket.onclose = () => {
      window.clearTimeout(timer);
      if (this.ws !== socket) return;
      this.ws = null;
      if (!this.stopped) this.fallback();
    };
  }

  private fallback(): void {
    if (this.stopped) return;
    this.setStatus("polling");
    this.awarenessSent = false;
    if (this.pollTimer !== null) return;
    void this.pollOnce();
    this.pollTimer = window.setInterval(() => void this.pollOnce(), POLL_MS);
    void this.flush();
    this.sendAwareness();
  }

  private async pollOnce(): Promise<void> {
    if (this.stopped) return;
    try {
      const response = await fetch(`/api/v1${this.basePath}/events?after=${this.cursor}&limit=200`, {
        cache: "no-store",
      });
      if (!response.ok) {
        this.setStatus("offline");
        return;
      }
      const body = (await response.json()) as WireMessage;
      for (const event of body.events ?? []) this.applyEvent(event);
      if (typeof body.cursor === "number") this.cursor = Math.max(this.cursor, body.cursor);
      if (this.status !== "websocket") this.setStatus("polling");
      this.error = body.truncated ? "事件日志已裁剪，请载入快照后继续" : null;
      this.emit();
    } catch {
      this.setStatus("offline");
    }
  }

  private handleMessage(raw: string): void {
    let body: WireMessage;
    try {
      body = JSON.parse(raw) as WireMessage;
    } catch {
      return;
    }
    if (body.type === "sync") {
      for (const event of body.events ?? []) this.applyEvent(event);
      if (typeof body.cursor === "number") this.cursor = Math.max(this.cursor, body.cursor);
      if (typeof body.can_write === "boolean") this.canWrite = body.can_write;
      if (body.has_more && this.ws?.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: "sync", after: this.cursor }));
      }
      this.emit();
      return;
    }
    if (body.type === "event" && typeof body.seq === "number" && body.data) {
      this.applyEvent({
        seq: body.seq,
        kind: body.kind ?? "update",
        actor: body.actor,
        data: body.data,
        created_at: "",
      });
      return;
    }
    if (body.type === "presence" && body.actor) {
      const id = body.actor.id;
      this.participants = this.participants.filter((item) => item.id !== id);
      if (body.event === "join") {
        this.participants.push({
          id,
          name: body.actor.name,
          color: colorFor(id),
          seenAt: Date.now(),
        });
      }
      this.emit();
      return;
    }
    if (body.type === "error" && body.code) {
      this.error = `协作服务拒绝了消息：${body.code}`;
      this.emit();
    }
  }

  private applyEvent(event: WireEvent): void {
    if (typeof event.seq === "number") this.cursor = Math.max(this.cursor, event.seq);
    if (event.kind === "update") {
      try {
        Y.applyUpdate(this.doc, base64ToBytes(event.data), this.remoteOrigin);
      } catch {
        this.error = "收到无法应用的协作更新";
      }
    } else if (event.kind === "awareness") {
      const actor = event.actor ?? {
        id: event.actor_id ?? "",
        name: event.actor_name ?? "协作者",
      };
      if (actor.id) {
        this.participants = this.participants.filter((item) => item.id !== actor.id);
        this.participants.push({
          id: actor.id,
          name: actor.name,
          color: colorFor(actor.id),
          seenAt: Date.now(),
        });
      }
    }
    this.emit();
  }

  private sendAwareness(): void {
    if (this.awarenessSent) return;
    const body = JSON.stringify({ name: this.displayName, color: colorFor(this.clientId) });
    const data = bytesToBase64(new TextEncoder().encode(body));
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "awareness", data }));
      this.awarenessSent = true;
    } else if (this.status === "polling" || this.status === "offline") {
      void this.postEvent("awareness", data).then((sent) => {
        this.awarenessSent = sent;
      });
    }
  }

  private async postEvent(kind: "update" | "awareness", data: string): Promise<boolean> {
    try {
      const response = await fetch(`/api/v1${this.basePath}/events`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, data }),
      });
      return response.ok;
    } catch {
      return false;
    }
  }

  private async flush(): Promise<void> {
    while (this.queue.length > 0) {
      const update = this.queue[0];
      const data = bytesToBase64(update);
      if (this.ws?.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: "update", data }));
        this.queue.shift();
        continue;
      }
      if (this.status !== "polling" && this.status !== "offline") return;
      if (!(await this.postEvent("update", data))) {
        this.setStatus("offline");
        return;
      }
      this.queue.shift();
      if (this.status === "offline") this.setStatus("polling");
    }
  }
}
