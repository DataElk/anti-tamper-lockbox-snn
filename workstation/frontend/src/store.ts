import { create } from "zustand";
import { motion } from "./motion";
import {
  filmReply,
  filming,
  interrupted,
  record,
  review,
  transport,
} from "./take";
import { defaultMount, enclosureRow, type Mount } from "./mount";

export type Source = "mock" | "golden" | "file" | "serial";
export type Result = {
  pred: number | null;
  origin: string;
  bench?: boolean;
  direct?: number | null;
  counts: number[];
  status: number;
};
type State = {
  source: Source;
  latch: boolean | null;
  sw3: number | boolean | null;
  sw3_override: boolean;
  opening?: {
    counts: number[];
    style: string | null;
    phase: "idle" | "settling" | "capturing" | "saved";
    reason: string;
    elapsed: number;
    undo: string | null;
  };
  active: boolean;
  remaining: number;
  saved: number;
  counts: number[];
  counted_session: string;
  run_label: number | null;
  practice: boolean;
  phase: "idle" | "ready" | "capturing" | "saved" | "settling";
  reason: string;
  last_take: null | {
    trace: number[];
    peak: number;
    spikes: number;
    int1: number;
    first: number;
  };
  rejected: number;
  destination: string;
  ports: string[];
  connected: boolean;
  s3_port: string | null;
  c3_port: string | null;
  saved_s3_port: string | null;
  sensor_mounting: Mount;
  streaming: boolean;
  trained?: boolean;
  fpga?: {
    verified: boolean;
    port: string | null;
    hybrid: boolean;
    pcOnly: boolean;
    reason: string;
    windows: number;
    cycles: number | null;
    rtt: number | null;
    theta: number;
  } | null;
  seen: number | null;
  deskFresh: boolean;
  ownerPresent?: boolean;
  desk: null | {
    desk_armed: boolean;
    phone_ap?: boolean;
    power_uw: number | null;
    channel: number;
    queue_drops?: number;
    seq_gaps?: number;
    rx_pkts?: number;
    bad_frames?: number;
  };
};
export const names = [
  "Heavy bump",
  "Sliding",
  "Lid pry",
  "Power tool",
  "Opening",
];
export const sourceNames = {
  mock: "Simulated",
  golden: "Golden replay",
  file: "Clip replay",
  serial: "Serial",
};
export const initial: State = {
  source: "mock",
  ports: [],
  connected: false,
  s3_port: null,
  c3_port: null,
  saved_s3_port: null,
  sensor_mounting: defaultMount,
  streaming: false,
  latch: null,
  sw3: null,
  sw3_override: false,
  active: false,
  remaining: 0,
  saved: 0,
  counted_session: "",
  counts: [0, 0, 0, 0],
  practice: false,
  run_label: null,
  phase: "idle",
  reason: "",
  last_take: null,
  rejected: 0,
  destination: "",
  seen: null,
  deskFresh: false,
  desk: null,
};
type Phase = "quiet" | "alert" | "grace" | "threat";
type LogEntry = { timestamp: string; event: string; source: string };
type Snapshot = {
  mount: Mount;
  s: State;
  online: boolean;
  error: string;
  available: string[];
  phase: Phase;
  incident: Result | null;
  events: LogEntry[];
  result: Result | null;
};
export const useStation = create<Snapshot>(() => ({
  mount: defaultMount,
  s: initial,
  online: false,
  error: "",
  available: [],
  phase: "quiet",
  incident: null,
  events: [],
  result: null,
}));
const set = useStation.setState;
export const time = () => new Date().toTimeString().slice(0, 8);
function log(event: string, source: string) {
  const entry = { timestamp: time(), event, source };
  set((v) => ({ events: [entry, ...v.events].slice(0, 100) }));
}
let grace = 0;
export function resetPreview() {
  record("action", "Preview reset");
  grace = 0;
  set({ phase: "quiet", incident: null });
  log("Preview reset", "Simulator");
}
export function respond(next: "grace" | "threat") {
  record("action", next === "grace" ? "Acknowledge" : "Escalate alarm");
  const { s, online } = useStation.getState();
  const connected =
    online && s.source === "serial" && s.ports.includes("s3") && s.deskFresh;
  if (connected) send(next === "grace" ? "ack" : "alarm");
  if (next === "grace") grace = Date.now() + 15000;
  log(
    next === "grace" ? "Acknowledged · 15 s grace" : "Alarm escalated",
    connected ? "S3 request" : "Simulator",
  );
  set({ phase: next });
}
export type Point = {
  v: number[];
  label?: number;
  edge?: boolean;
  int1?: boolean;
  boundary?: boolean;
};
export const data = {
  samples: [] as Point[],
  last: 0,
  baseline: [0, 0, 256],
  cursor: -1,
};
let version = 0,
  edge: boolean | null = null;
export function tare() {
  data.baseline = data.samples.at(-1)?.v.slice(0, 3) ?? [0, 0, 256];
  data.samples = [];
  record("clear", data.baseline);
  log("Display tared", "Scope");
}
export function setMount(mount: Mount) {
  const state = useStation.getState();
  if (state.s.active || state.mount === mount) return;
  send("mount", { sensor_mounting: mount });
}

function resetDisplay() {
  edge = null;
  data.samples = [];
  data.last = 0;
  motion.reset();
  data.baseline = [0, 0, 256];
  record("clear", data.baseline);
}
function reset() {
  resetDisplay();
  grace = 0;
  set({ result: null, incident: null, events: [], phase: "quiet", error: "" });
}
function receive(m: {
  version: number;
  state?: State;
  error?: string;
  available?: string[];
  rows?: number[][];
  levels?: number[];
  activity?: number[];
  edge?: boolean | number | null;
  boundary?: boolean;
  result?: Result;
  alert?: Result;
  handling?: {
    pred: number | null;
    name: string;
    origin: string;
    attack: boolean;
    classifier?: string;
  };
  radio?: { pred: number; origin: string };
}) {
  if (m.version !== version) {
    version = m.version;
    reset();
  }
  if (m.state) {
    const previous = useStation.getState();
    if (
      !previous.online ||
      previous.s.source !== m.state.source ||
      !previous.events.length
    )
      log("Source selected", sourceNames[m.state.source]);
    if (previous.s.fpga?.verified !== m.state.fpga?.verified && m.state.fpga) {
      const hw = m.state.fpga;
      set({ result: null });
      if (hw.verified) log("Self-test passed · " + hw.port, "Tang Nano 9K");
      else if (previous.s.fpga?.verified || hw.pcOnly || hw.reason)
        log("PC detection", "Extra Trees");
    }
    if (previous.s.desk && m.state.desk) {
      for (const name of ["seq_gaps", "queue_drops", "bad_frames"] as const) {
        const count = m.state.desk[name];
        if (count != null && count > (previous.s.desk[name] ?? count))
          log(name + " " + count, "S3");
      }
    }
    if (!!previous.s.ownerPresent !== !!m.state.ownerPresent) {
      grace = 0;
      set({ phase: "quiet", incident: null });
      log(
        m.state.ownerPresent
          ? "Phone connected · Disarmed"
          : m.state.deskFresh
            ? "Phone left · Armed"
            : "Presence expired",
        "S3 Wi-Fi",
      );
    }
    if (previous.s.sw3_override !== m.state.sw3_override)
      log(m.state.sw3_override ? "Force Locked" : "Hardware SW3", "Bridge");
    if (previous.s.active !== m.state.active)
      log(
        m.state.active ? "Recording started" : "Recording stopped",
        "Capture",
      );
    const mount = m.state.sensor_mounting ?? defaultMount;
    if (previous.mount !== mount && m.state.source === "serial") {
      resetDisplay();
      log(mount, "Sensor mounting");
    }
    set({ s: m.state, online: true, mount });
    if (useStation.getState().phase === "grace" && Date.now() > grace)
      set({ phase: "quiet", incident: null });
  }
  if (m.available) set({ available: m.available });
  if (m.error) set({ error: m.error });
  if (m.rows) {
    data.last = performance.now();
    const { s, mount } = useStation.getState();
    const rows =
      s.source === "serial"
        ? m.rows.map((row) => enclosureRow(row, mount))
        : m.rows;
    motion.push(rows, data.last, m.boundary);
    for (const [i, v] of rows.entries()) {
      const point: Point = { v, boundary: !!m.boundary && i === 0 };
      const level = m.levels?.[i] ?? m.edge;
      if (m.activity) point.int1 = Boolean(m.activity[i]);
      if (m.boundary && i === 0 && m.levels) edge = null;
      if (level != null && edge !== Boolean(level)) {
        if (edge !== null) point.edge = Boolean(level);
        edge = Boolean(level);
      } else if (level === null) edge = null;
      data.samples.push(point);
    }
    if (data.samples.length > 1000)
      data.samples.splice(0, data.samples.length - 1000);
    if (transport.recording) {
      transport.samples += rows.length;
      if (m.boundary && transport.samples > rows.length) transport.gaps++;
      record("points", data.samples.slice(-rows.length));
    }
  }
  if (m.radio) log("Node alert · " + names[m.radio.pred], m.radio.origin);
  if (m.handling) {
    const h = m.handling;
    const state = useStation.getState();
    log(
      h.name + (h.pred == null ? "" : h.attack ? " · tamper" : " · benign"),
      h.origin === "SNN" && h.classifier === "Extra Trees"
        ? "SNN accelerator"
        : h.origin,
    );
    if (
      !state.s.ownerPresent &&
      h.attack &&
      state.phase === "quiet" &&
      Date.now() >= grace
    )
      set({
        phase: "alert",
        incident: { pred: h.pred, origin: h.origin, counts: [], status: 0 },
      });
    return;
  }
  const r = m.alert ?? m.result;
  if (!r) return;
  const state = useStation.getState();
  if (m.result) {
    set({ result: r });
    const p = data.samples.at(-1);
    if (p && r.pred !== null) {
      p.label = r.pred;
      record("label", r.pred);
    }
  }
  if (
    state.s.ownerPresent ||
    r.pred === null ||
    r.pred < 2 ||
    r.pred === 4 ||
    r.direct !== undefined ||
    (!m.alert && state.s.source === "serial" && !r.bench)
  )
    return;
  if (
    !(m.alert && state.incident?.bench) &&
    (state.phase === "threat" || state.phase === "alert" || Date.now() < grace)
  ) {
    if (m.alert) log(names[r.pred], r.origin);
    return;
  }
  set({ phase: "alert", incident: r });
  log(names[r.pred] + " detected", r.origin);
}
// wait for the bridge to echo the switch state before moving the lid
export function toggleLatch() {
  const { online, s } = useStation.getState();
  if (online && !s.active) send("latch", { enabled: !s.sw3_override });
}

let ws: WebSocket;
export function send(op: string, fields: object = {}) {
  if (review) return;
  record("request", { op, ...fields });
  set({ error: "" });
  if (ws?.readyState === 1) ws.send(JSON.stringify({ op, ...fields }));
  else set({ error: "Bridge offline" });
}
export function connect() {
  const port = import.meta.env.VITE_WORKSTATION_PORT || "8765";
  ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  if (filming)
    transport.write = (fields) =>
      ws.send(JSON.stringify({ op: "take", ...fields }));
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.film) {
      filmReply(m.film);
      return;
    }
    record("bridge", m);
    receive(m);
  };
  ws.onclose = () => {
    interrupted();
    version = 0;
    reset();
    set({
      online: false,
      s: initial,
      error: "Bridge offline · retrying (one client only)",
    });
    setTimeout(connect, 1800);
  };
}
