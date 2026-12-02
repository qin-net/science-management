import type { TaskPriority, TaskStatus } from "./types";

export const STATUSES: TaskStatus[] = ["todo", "doing", "blocked", "done", "cancelled"];

export const STATUS_LABELS: Record<TaskStatus, string> = {
  todo: "待办",
  doing: "进行中",
  blocked: "受阻",
  done: "完成",
  cancelled: "已取消",
};

export const PRIORITY_LABELS: Record<TaskPriority, string> = {
  low: "低",
  normal: "普通",
  high: "高",
};
