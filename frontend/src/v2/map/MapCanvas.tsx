import { useEffect, useMemo, useRef, useState } from "react";
import {
  Background, Handle, MarkerType, Position, ReactFlow,
  type Edge, type Node, type NodeProps, type ReactFlowInstance, type XYPosition,
} from "@xyflow/react";
import ELK from "elkjs/lib/elk-api";
import workerUrl from "elkjs/lib/elk-worker.min.js?url";
import "@xyflow/react/dist/style.css";

import { AgentAvatar } from "../../components/AgentAvatar";
import { useI18n } from "../../lib/i18n";
import { statusLabel, taskOwner, total, type Graph, type Item, type Relation } from "./graph";

const width = 232;
const height = 106;
const fitOptions = { padding: { x: 14, top: 24, bottom: 68 }, maxZoom: 1.1 };
type Positions = Record<string, XYPosition>;
type CardNode = Node<{ item: Item; active: boolean; choose: (id: string) => void }, "card">;

function Card({ data }: NodeProps<CardNode>) {
  const es = useI18n().locale === "es";
  const { item, active, choose } = data;
  const { agent, task } = item;
  const status = task?.status ?? agent?.status ?? "";
  const waiting = task?.status === "ready" && !!task.waiting_for.length;
  const tone = waiting || status === "blocked" ? "warn" : ["done", "running"].includes(status) ? "success"
    : ["failed", "error", "cancelled"].includes(status) ? "error" : status === "stopped" ? "neutral" : "info";
  return (
    <div className="map-card" data-active={active} data-tone={tone}>
      <Handle id="from-above" type="target" position={Position.Top} isConnectable={false} />
      <Handle id="up" type="source" position={Position.Top} className="map-extra-port" style={{ left: "78%" }} />
      <Handle id="from-below" type="target" position={Position.Bottom} className="map-extra-port" style={{ left: "78%" }} />
      <Handle id="right" type="source" position={Position.Right} className="map-extra-port" style={{ top: "35%" }} />
      <Handle id="from-left" type="target" position={Position.Left} className="map-extra-port" style={{ top: "35%" }} />
      <Handle id="left" type="source" position={Position.Left} className="map-extra-port" style={{ top: "65%" }} />
      <Handle id="from-right" type="target" position={Position.Right} className="map-extra-port" style={{ top: "65%" }} />
      <button type="button" onClick={() => choose(item.id)} title={item.title} aria-pressed={active}>
        <span className="map-card-heading">
          {agent && <AgentAvatar agent={agent} sizeClass="h-8 w-8" roundedClass="rounded-lg" />}
          <span className="map-card-title">{item.title}</span>
        </span>
        <span className="map-card-meta">
          <span className="v2-pill" data-tone={tone}>
            <span className="v2-pill-dot" />
            {waiting ? (es ? "En espera" : "Waiting") : statusLabel(status, es)}
          </span>
          <span>{task ? taskOwner(item, es) : agent?.runtime_type.toUpperCase()}</span>
        </span>
        <span className="map-card-caption">
          {task ? item.channel : es
            ? `${agent?.running} en curso · ${agent?.queued} en cola`
            : `${agent?.running} running · ${agent?.queued} queued`}
        </span>
      </button>
      <Handle id="down" type="source" position={Position.Bottom} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { card: Card };

function makeEdge(link: Relation, selected: string, positions: Map<string, XYPosition>): Edge {
  const { source, target, traffic, waiting } = link;
  const from = positions.get(source)!;
  const to = positions.get(target)!;
  const horizontal = Math.abs(from.y - to.y) < height;
  const reverse = to.y < from.y;
  const right = to.x > from.x;
  const color = waiting ? "var(--v2-warning)" : traffic?.delegate ? "var(--v2-accent)"
    : waiting === false ? "var(--v2-success)" : "var(--v2-text-secondary)";
  return {
    id: `${source}:${target}`, source, target,
    sourceHandle: horizontal ? (right ? "right" : "left") : reverse ? "up" : "down",
    targetHandle: horizontal ? (right ? "from-left" : "from-right") : reverse ? "from-below" : "from-above",
    type: traffic ? "default" : "smoothstep",
    markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
    label: traffic ? String(total(traffic)) : undefined,
    labelStyle: { fill: "var(--v2-text)", fontSize: 12, fontWeight: 600 },
    labelBgStyle: { fill: "var(--v2-bg-raised)", stroke: "var(--v2-border)" },
    style: {
      stroke: color, strokeWidth: selected && [source, target].includes(selected) ? 3 : 1.7,
      strokeDasharray: waiting ? "6 4" : undefined,
    },
  };
}

function readPositions(key: string): Positions {
  try {
    const raw = JSON.parse(localStorage.getItem(key) ?? "{}");
    return Object.fromEntries(Object.entries(raw as Positions).filter(([, p]) =>
      Number.isFinite(p?.x) && Number.isFinite(p?.y)));
  } catch {
    return {};
  }
}

function useLayout(graph: Graph) {
  const topology = JSON.stringify({
    children: graph.items.map(i => ({ id: i.id, width, height })),
    edges: graph.links.map(l => ({ id: `${l.source}:${l.target}`, sources: [l.source], targets: [l.target] })),
  });
  const [layout, setLayout] = useState<{ key: string; points: Positions; fallback: boolean }>();
  const engine = useRef<InstanceType<typeof ELK> | null>(null);
  useEffect(() => () => {
    engine.current?.terminateWorker();
    engine.current = null;
  }, []);
  useEffect(() => {
    const input = JSON.parse(topology);
    let cancelled = false;
    function fallback() {
      if (cancelled) return;
      const columns = Math.ceil(Math.sqrt(input.children.length));
      const points = Object.fromEntries(input.children.map(({ id }: Item, i: number) =>
        [id, { x: (i % columns) * (width + 38), y: Math.floor(i / columns) * (height + 72) }]));
      setLayout({ key: topology, points, fallback: true });
    }
    const timer = window.setTimeout(fallback, 6000);
    async function arrange() {
      try {
        engine.current ??= new ELK({ workerUrl });
        const result = await engine.current.layout({ id: "fleet", ...input }, {
          layoutOptions: {
            "elk.algorithm": "layered", "elk.direction": "DOWN",
            "elk.spacing.nodeNode": "36", "elk.spacing.componentComponent": "38",
            "elk.layered.spacing.nodeNodeBetweenLayers": "76", "elk.aspectRatio": "1.8",
          },
        });
        if (cancelled) return;
        const points = Object.fromEntries((result.children ?? []).map(n => [n.id, { x: n.x ?? 0, y: n.y ?? 0 }]));
        setLayout({ key: topology, points, fallback: false });
      } catch {
        fallback();
      } finally {
        window.clearTimeout(timer);
      }
    }
    void arrange();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [topology]);
  return layout?.key === topology ? layout : undefined;
}

type CanvasProps = {
  graph: Graph;
  storageKey: string;
  selected: string;
  choose: (id: string) => void;
  reparent?: (child: string, parent: string) => void;
};

export function MapCanvas({ graph, storageKey, selected, choose, reparent }: CanvasProps) {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const layout = useLayout(graph);
  const [positions, setPositions] = useState(() => readPositions(storageKey));
  const [dragging, setDragging] = useState<{ id: string; position: XYPosition }>();
  const flow = useRef<ReactFlowInstance<CardNode> | null>(null);
  const pane = useRef<HTMLDivElement>(null);
  const nodes = useMemo<CardNode[]>(() => graph.items.map(item => ({
    id: item.id, type: "card", width, height,
    position: dragging?.id === item.id ? dragging.position : positions[item.id] ?? layout?.points[item.id] ?? { x: 0, y: 0 },
    data: { item, active: selected === item.id, choose },
  })), [graph.items, layout, positions, selected, choose, dragging]);
  const edges = useMemo(() => {
    const points = new Map(nodes.map(n => [n.id, n.position]));
    return graph.links.map(link => makeEdge(link, selected, points));
  }, [graph.links, nodes, selected]);
  function fit() {
    void flow.current?.fitView(fitOptions);
  }
  useEffect(() => {
    if (!pane.current || !layout) return;
    const observer = new ResizeObserver(fit);
    observer.observe(pane.current);
    return () => observer.disconnect();
  }, [layout]);
  function save(next: Positions) {
    setPositions(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      return;
    }
  }
  return (
    <div className="map-canvas" ref={pane}>
      {!layout ? <span role="status" className="map-loading">{t("v2.loading")}</span> : (
        <ReactFlow<CardNode>
          nodes={nodes} edges={edges} nodeTypes={nodeTypes}
          fitView fitViewOptions={fitOptions} minZoom={0.08} maxZoom={2}
          onInit={instance => { flow.current = instance; }}
          onPaneClick={() => choose("")}
          onNodesChange={changes => {
            for (const change of changes) {
              if (change.type === "position" && change.position && change.dragging) {
                setDragging({ id: change.id, position: change.position });
              }
            }
          }}
          onNodeDragStop={(_, node) => {
            setDragging(undefined);
            if (reparent) {
              const parent = nodes.find(n => n.id !== node.id && Math.abs(n.position.x - node.position.x) < width / 2 &&
                Math.abs(n.position.y - node.position.y) < height / 2);
              if (parent) reparent(node.id, parent.id);
              else choose(node.id);
            } else {
              save({ ...positions, [node.id]: node.position });
            }
          }}
          nodesConnectable={false} elementsSelectable={false} nodesFocusable={false} edgesFocusable={false}
          deleteKeyCode={null} zoomOnDoubleClick={false} preventScrolling={false}
        >
          <Background gap={20} size={1.2} color="var(--v2-border-strong)" />
        </ReactFlow>
      )}
      <div className="map-tools">
        <button aria-label={es ? "Acercar" : "Zoom in"} onClick={() => void flow.current?.zoomIn()}>+</button>
        <button aria-label={es ? "Alejar" : "Zoom out"} onClick={() => void flow.current?.zoomOut()}>−</button>
        <button onClick={fit}>{es ? "Ajustar" : "Fit"}</button>
        <button onClick={() => { save({}); requestAnimationFrame(fit); }}>{es ? "Reordenar" : "Reset layout"}</button>
      </div>
      {layout?.fallback && <span className="map-fallback">{es ? "Distribución en cuadrícula" : "Grid layout"}</span>}
    </div>
  );
}
