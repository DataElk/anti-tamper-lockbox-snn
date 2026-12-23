import type { Contact } from "./motion";

export const review = import.meta.env.VITE_LOCKBOX_TAKE === "review";
export const filming = import.meta.env.VITE_LOCKBOX_TAKE === "record";
export type Pose = {
  camera: number[];
  lift: number;
  lid: number;
  pos: number[];
  rotation: number[];
  opacity: number;
  reveal: number;
  dispersion: number;
  clock: number;
  status: Contact;
};
export const pose: Pose = {
  camera: [0.61, 0.43, 1],
  lift: 0,
  lid: 0,
  pos: [0, 0.03785, 0],
  rotation: [0, 0, 0, 1],
  opacity: 0,
  reveal: 0,
  dispersion: 0,
  clock: 0,
  status: "Awaiting data",
};
export const transport = {
  at: 0,
  wall: 0,
  start: 0,
  recording: false,
  samples: 0,
  markers: 0,
  gaps: 0,
  message: "",
  busy: false,
  write: (_: object) => {},
};
export type Entry = { at: number; kind: string; value: any };
let batch: Entry[] = [];
let size = 0;
export function flush() {
  if (!batch.length) return;
  transport.write({ action: "batch", records: batch });
  batch = [];
  size = 0;
}
export function record(kind: string, value: unknown) {
  if (!transport.recording) return;
  const entry = { at: performance.now() - transport.start, kind, value };
  const encoded = JSON.stringify(entry);
  if (size + encoded.length > 12000) flush();
  batch.push(JSON.parse(encoded));
  size += encoded.length;
}
export function filmReply(m: { status: string; name: string; lost?: number }) {
  const t = transport;
  t.busy = false;
  t.message =
    m.status +
    " · " +
    m.name +
    (m.lost ? " · " + m.lost + " lost messages" : "");
  if (m.status === "error") {
    t.recording = false;
    batch = [];
    size = 0;
  }
}
export function interrupted() {
  if (!transport.recording && !transport.busy) return;
  filmReply({ status: "error", name: "Disconnected · take incomplete" });
}
export const displayDate = () =>
  review ? new Date(transport.wall + transport.at) : new Date();
