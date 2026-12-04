/** LAB-22 client-side mirror of the server DAG rules, used for immediate feedback only. */

import type {
  FlowEdgeSpec,
  FlowIssue,
  FlowNodeSpec,
  FlowNodeType,
  FlowPort,
  FlowRunNodeStatus,
  FlowRunStatus,
} from "@/lib/types";

export type FlowField = {
  key: string;
  label: string;
  required: boolean;
  kind: "text" | "number";
  placeholder?: string;
};

export type FlowTemplate = {
  label: string;
  description: string;
  inputs: [string, string][];
  outputs: [string, string][];
  fields: FlowField[];
};

export const FLOW_TEMPLATES: Record<FlowNodeType, FlowTemplate> = {
  dataset: {
    label: "数据集",
    description: "冻结的数据集版本，输出 dataset 类型的端口。",
    inputs: [],
    outputs: [["dataset", "dataset"]],
    fields: [
      { key: "source", label: "数据源", required: true, kind: "text", placeholder: "例如 benchmark-v1" },
      { key: "split", label: "数据划分", required: false, kind: "text", placeholder: "train/val/test" },
    ],
  },
  preprocess: {
    label: "预处理",
    description: "清洗、归一化或特征处理，输入与输出都是 dataset。",
    inputs: [["data", "dataset"]],
    outputs: [["data", "dataset"]],
    fields: [
      { key: "method", label: "处理方法", required: true, kind: "text", placeholder: "例如 normalize" },
      { key: "seed", label: "随机种子", required: false, kind: "number", placeholder: "0" },
    ],
  },
  train: {
    label: "训练",
    description: "在数据集上训练模型，输出 model 类型的端口。",
    inputs: [["data", "dataset"]],
    outputs: [["model", "model"]],
    fields: [
      { key: "model", label: "模型", required: true, kind: "text", placeholder: "例如 resnet" },
      { key: "epochs", label: "训练轮数", required: false, kind: "number", placeholder: "10" },
      { key: "learning_rate", label: "学习率", required: false, kind: "number", placeholder: "0.001" },
    ],
  },
  evaluate: {
    label: "评价",
    description: "用模型和测试数据计算指标，输出 metrics。",
    inputs: [["model", "model"], ["data", "dataset"]],
    outputs: [["metrics", "metrics"]],
    fields: [
      { key: "metric", label: "指标", required: true, kind: "text", placeholder: "例如 accuracy" },
      { key: "split", label: "评价划分", required: false, kind: "text", placeholder: "test" },
    ],
  },
  statistics: {
    label: "统计",
    description: "对指标做统计检验，输出 report。",
    inputs: [["metrics", "metrics"]],
    outputs: [["report", "report"]],
    fields: [
      { key: "test", label: "检验方法", required: true, kind: "text", placeholder: "例如 welch" },
      { key: "alpha", label: "显著性水平", required: false, kind: "number", placeholder: "0.05" },
    ],
  },
  chart: {
    label: "图表",
    description: "从统计报告生成图表，输出 chart。",
    inputs: [["report", "report"]],
    outputs: [["chart", "chart"]],
    fields: [
      { key: "chart_type", label: "图表类型", required: true, kind: "text", placeholder: "例如 bar" },
      { key: "title", label: "图表标题", required: false, kind: "text", placeholder: "可选" },
    ],
  },
};

export const FLOW_NODE_TYPES = Object.keys(FLOW_TEMPLATES) as FlowNodeType[];

export const TYPE_ORDER: FlowNodeType[] = [
  "dataset",
  "preprocess",
  "train",
  "evaluate",
  "statistics",
  "chart",
];

export const DATA_TYPE_LABELS: Record<string, string> = {
  dataset: "数据集",
  model: "模型",
  metrics: "指标",
  report: "报告",
  chart: "图表",
};

export const RUN_STATUS_LABELS: Record<FlowRunStatus, string> = {
  queued: "已排队",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  unavailable: "执行器不可用",
};

export const NODE_STATUS_LABELS: Record<FlowRunNodeStatus, string> = {
  pending: "等待执行",
  running: "运行中",
  succeeded: "成功",
  failed: "失败",
  blocked: "被上游阻塞",
  skipped: "已跳过",
  cancelled: "已取消",
  not_executed: "未执行",
};

const ISSUE_LABELS: Record<string, string> = {
  flow_empty: "流程至少需要一个节点",
  flow_too_many_nodes: "流程节点不能超过 30 个",
  flow_too_many_edges: "流程连线不能超过 60 条",
  flow_node_key_invalid: "节点标识只能使用小写字母、数字、下划线和连字符",
  flow_node_duplicate: "节点标识不能重复",
  flow_node_type: "节点类型不在允许范围内",
  flow_node_label: "节点名称需要 1 到 200 个字符",
  flow_params_bounds: "参数只能是字符串、数字或布尔值，且不能超过大小上限",
  flow_required_param: "节点缺少必填参数",
  flow_position: "节点位置无效",
  flow_edge_node_unknown: "连线指向不存在的节点",
  flow_edge_self: "节点不能连接到自己",
  flow_edge_port_unknown: "连线使用了不存在的端口",
  flow_edge_type_mismatch: "端口数据类型不匹配",
  flow_edge_duplicate: "重复的连线",
  flow_input_multiple: "一个输入端口只能接一条连线",
  flow_input_unconnected: "必填输入端口还没有连线",
  flow_cycle: "流程中存在环路，无法保存或运行",
};

export function describeFlowIssue(code: string): string {
  return ISSUE_LABELS[code] ?? code;
}

export function describeIssues(issues: FlowIssue[]): string {
  return issues
    .map((issue) => {
      const where = issue.node_key ? `（${issue.node_key}${issue.field ? ` · ${issue.field}` : ""}）` : "";
      return `${describeFlowIssue(issue.code)}${where}`;
    })
    .join("；");
}

export function portsOf(kind: FlowNodeType): { inputs: FlowPort[]; outputs: FlowPort[] } {
  const template = FLOW_TEMPLATES[kind];
  return {
    inputs: template.inputs.map(([name, data_type]) => ({ name, data_type })),
    outputs: template.outputs.map(([name, data_type]) => ({ name, data_type })),
  };
}

export function defaultParams(kind: FlowNodeType): Record<string, string> {
  const params: Record<string, string> = {};
  for (const field of FLOW_TEMPLATES[kind].fields) {
    if (field.required) params[field.key] = "";
  }
  return params;
}

export function newNode(
  kind: FlowNodeType,
  existing: FlowNodeSpec[],
  position: { x: number; y: number },
): FlowNodeSpec {
  let index = 1;
  let key = `${kind}_${index}`;
  const used = new Set(existing.map((node) => node.node_key));
  while (used.has(key)) {
    index += 1;
    key = `${kind}_${index}`;
  }
  const ports = portsOf(kind);
  return {
    node_key: key,
    node_type: kind,
    label: FLOW_TEMPLATES[kind].label,
    params: defaultParams(kind),
    input_ports: ports.inputs,
    output_ports: ports.outputs,
    position,
  };
}

function portType(ports: FlowPort[], name: string): string | null {
  return ports.find((port) => port.name === name)?.data_type ?? null;
}

export function validateDraft(nodes: FlowNodeSpec[], edges: FlowEdgeSpec[]): FlowIssue[] {
  const issues: FlowIssue[] = [];
  if (nodes.length === 0) {
    issues.push({ code: "flow_empty", message: "" });
    return issues;
  }
  if (nodes.length > 30) issues.push({ code: "flow_too_many_nodes", message: "" });
  if (edges.length > 60) issues.push({ code: "flow_too_many_edges", message: "" });
  const byKey = new Map<string, FlowNodeSpec>();
  for (const node of nodes) {
    if (byKey.has(node.node_key)) {
      issues.push({ code: "flow_node_duplicate", message: "", node_key: node.node_key });
    }
    byKey.set(node.node_key, node);
    for (const field of FLOW_TEMPLATES[node.node_type].fields.filter((item) => item.required)) {
      const value = node.params[field.key];
      if (value === undefined || (typeof value === "string" && !value.trim())) {
        issues.push({
          code: "flow_required_param",
          message: "",
          node_key: node.node_key,
          field: field.key,
        });
      }
    }
  }
  const seen = new Set<string>();
  const incoming = new Map<string, number>();
  const following = new Map<string, Set<string>>();
  for (const edge of edges) {
    const source = byKey.get(edge.source_node_key);
    const target = byKey.get(edge.target_node_key);
    if (!source || !target) {
      issues.push({ code: "flow_edge_node_unknown", message: "", node_key: edge.source_node_key });
      continue;
    }
    if (source.node_key === target.node_key) {
      issues.push({ code: "flow_edge_self", message: "", node_key: source.node_key });
      continue;
    }
    const sourceType = portType(source.output_ports, edge.source_port);
    const targetType = portType(target.input_ports, edge.target_port);
    if (sourceType === null) {
      issues.push({ code: "flow_edge_port_unknown", message: "", node_key: source.node_key });
    }
    if (targetType === null) {
      issues.push({ code: "flow_edge_port_unknown", message: "", node_key: target.node_key });
    }
    if (sourceType !== null && targetType !== null && sourceType !== targetType) {
      issues.push({
        code: "flow_edge_type_mismatch",
        message: "",
        node_key: target.node_key,
        field: edge.target_port,
      });
    }
    const id = [edge.source_node_key, edge.source_port, edge.target_node_key, edge.target_port].join("|");
    if (seen.has(id)) {
      issues.push({ code: "flow_edge_duplicate", message: "", node_key: target.node_key });
    }
    seen.add(id);
    const slot = `${edge.target_node_key}|${edge.target_port}`;
    incoming.set(slot, (incoming.get(slot) ?? 0) + 1);
    if ((incoming.get(slot) ?? 0) > 1) {
      issues.push({
        code: "flow_input_multiple",
        message: "",
        node_key: target.node_key,
        field: edge.target_port,
      });
    }
    if (!following.has(source.node_key)) following.set(source.node_key, new Set());
    following.get(source.node_key)!.add(target.node_key);
  }
  for (const node of nodes) {
    for (const port of node.input_ports) {
      if (!incoming.get(`${node.node_key}|${port.name}`)) {
        issues.push({
          code: "flow_input_unconnected",
          message: "",
          node_key: node.node_key,
          field: port.name,
        });
      }
    }
  }
  const cycle = findCycle(following);
  if (cycle) {
    issues.push({ code: "flow_cycle", message: "", node_key: cycle[0] });
  }
  return issues;
}

function findCycle(graph: Map<string, Set<string>>): string[] | null {
  const state = new Map<string, number>();
  const stack: string[] = [];
  const visit = (key: string): string[] | null => {
    state.set(key, 1);
    stack.push(key);
    for (const next of graph.get(key) ?? []) {
      if ((state.get(next) ?? 0) === 0) {
        const found = visit(next);
        if (found) return found;
      } else if (state.get(next) === 1) {
        return [...stack.slice(stack.indexOf(next)), next];
      }
    }
    stack.pop();
    state.set(key, 2);
    return null;
  };
  for (const key of graph.keys()) {
    if ((state.get(key) ?? 0) === 0) {
      const found = visit(key);
      if (found) return found;
    }
  }
  return null;
}
