"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";

import {
  DATA_TYPE_LABELS,
  FLOW_TEMPLATES,
  NODE_STATUS_LABELS,
} from "@/lib/labFlow";
import type { FlowNodeSpec, FlowRunNodeStatus } from "@/lib/types";

export type GraphNodeData = {
  spec: FlowNodeSpec;
  status?: FlowRunNodeStatus;
};

/** One React Flow node shared by the editor and the read-only digital twin. */
export function FlowGraphNode({ data, selected }: NodeProps) {
  const { spec, status } = data as unknown as GraphNodeData;
  const template = FLOW_TEMPLATES[spec.node_type];
  return (
    <div className="flow-node" data-testid="flow-node" data-node-key={spec.node_key}>
      <div className="flow-node-head">
        <span className="flow-node-kind">{template.label}</span>
        <strong title={spec.label}>{spec.label || spec.node_key}</strong>
      </div>
      <div className="flow-node-ports">
        <span>
          {spec.input_ports.length
            ? spec.input_ports
                .map((port) => `${port.name}: ${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}`)
                .join("，")
            : "无输入"}
        </span>
        <span>
          {spec.output_ports
            .map((port) => `${port.name}: ${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}`)
            .join("，")}
        </span>
      </div>
      {status && (
        <span className={`flow-node-status status-${status}`} data-testid="flow-node-status">
          {NODE_STATUS_LABELS[status]}
        </span>
      )}
      {spec.input_ports.map((port, index) => (
        <Handle
          key={`in-${port.name}`}
          id={port.name}
          type="target"
          position={Position.Left}
          className="flow-handle flow-handle-in"
          style={{ top: `${((index + 1) / (spec.input_ports.length + 1)) * 100}%` }}
          aria-label={`输入端口 ${port.name}，${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}`}
        />
      ))}
      {spec.output_ports.map((port, index) => (
        <Handle
          key={`out-${port.name}`}
          id={port.name}
          type="source"
          position={Position.Right}
          className="flow-handle flow-handle-out"
          style={{ top: `${((index + 1) / (spec.output_ports.length + 1)) * 100}%` }}
          aria-label={`输出端口 ${port.name}，${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}`}
        />
      ))}
      {selected && <span className="visually-hidden">已选中</span>}
    </div>
  );
}

export const FLOW_NODE_TYPES = { flow: FlowGraphNode };
