import { useEffect, useRef, useState } from "react";
import { data, useStation } from "./store";
import {
  flush,
  record,
  review,
  transport as t,
  pose,
  type Entry,
} from "./take";
import "./film.css";

function toggle() {
  if (t.busy) return;
  if (t.recording) {
    record("end", { samples: t.samples, gaps: t.gaps });
    flush();
    t.recording = false;
    t.busy = true;
    t.message = "Saving…";
    t.write({ action: "stop" });
    return;
  }
  const state = useStation.getState();
  if (!state.online || state.s.active) {
    t.message = "Connect first and stop Dataset Capture";
    return;
  }
  t.samples = t.gaps = t.markers = 0;
  t.wall = Date.now();
  t.start = performance.now();
  t.busy = true;
  t.message = "Starting…";
  t.write({ action: "start", wall: t.wall });
  t.recording = true;
  record("initial", state);
  record("clear", data.baseline);
  for (let i = 0; i < data.samples.length; i += 80)
    record("history", data.samples.slice(i, i + 80));
  flush();
}
function marker() {
  if (t.recording) record("marker", ++t.markers);
}
function capture() {
  const unsub = useStation.subscribe((next, prev) => {
    if (!t.recording) return;
    const delta = Object.fromEntries(
      Object.entries(next).filter(
        ([k, v]) => prev[k as keyof typeof prev] !== v,
      ),
    );
    if (Object.keys(delta).length) record("state", delta);
  });
  function click(e: MouseEvent) {
    const b = (e.target as Element)?.closest("button,[role=menuitem]");
    if (!b || b.closest(".film")) return;
    record("click", {
      label: b.textContent?.trim(),
      title: b.getAttribute("title"),
      x: e.clientX / innerWidth,
      y: e.clientY / innerHeight,
    });
  }
  function key(e: KeyboardEvent) {
    if (e.repeat) return;
    if (e.key === "F8" || e.key === "F9") {
      e.preventDefault();
      e.key === "F8" ? toggle() : marker();
      return;
    }
    if (
      !(e.target as Element)?.closest("input,textarea,select") &&
      ["r", "l", "g", "1", "2", "Escape", "Enter", " "].includes(e.key)
    )
      record("key", e.key);
  }
  const warn = (e: BeforeUnloadEvent) => {
    if (t.recording || t.busy) {
      e.preventDefault();
      e.returnValue = true;
    }
  };
  const timer = setInterval(flush, 200);
  window.addEventListener("beforeunload", warn);
  window.addEventListener("click", click, true);
  window.addEventListener("keydown", key, true);
  return () => {
    clearInterval(timer);
    unsub();
    window.removeEventListener("click", click, true);
    window.removeEventListener("keydown", key, true);
    window.removeEventListener("beforeunload", warn);
  };
}

let entries: Entry[] = [],
  index = 0,
  duration = 0,
  playing = false,
  anchor = 0;
let marks: Entry[] = [];
// f9 looks 2 seconds ahead for a motion peak to help line up video
function syncPeaks(list: Entry[]) {
  const peaks: Entry[] = [];
  let last: number[] | undefined,
    until = -1,
    best = 0,
    marker = 0;
  for (const e of list) {
    if (e.kind === "marker") {
      until = e.at + 2000;
      marker = e.value;
      best = 0;
      last = undefined;
    }
    if (e.kind !== "points" || e.at > until) continue;
    for (const [i, point] of e.value.entries()) {
      const v = point.v;
      if (last && !point.boundary) {
        const energy = Math.hypot(
          v[0] - last[0],
          v[1] - last[1],
          v[2] - last[2],
        );
        if (energy > Math.max(16, best)) {
          const peak = {
            kind: "peak",
            at: Math.max(0, e.at - 5 * (e.value.length - 1 - i)),
            value: "Peak after mark " + marker,
          };
          if (best) peaks.pop();
          peaks.push(peak);
          best = energy;
        }
      }
      last = v;
    }
  }
  return peaks;
}
const initialPose = structuredClone(pose);
function seek(ms: number) {
  if (!entries.length) return;
  t.at = Math.max(0, Math.min(duration, ms));
  if (t.at >= duration) playing = false;
  if (!index || entries[index - 1].at > t.at) {
    index = 0;
    data.samples = [];
    data.last = 0;
    data.baseline = [0, 0, 256];
    Object.assign(pose, initialPose);
  }
  // replay saved ui state without triggering real commands
  const delta: Partial<ReturnType<typeof useStation.getState>> = {};
  while (index < entries.length && entries[index].at <= t.at) {
    const { kind, value, at } = entries[index++];
    switch (kind) {
      case "initial":
      case "state":
        Object.assign(delta, value);
        break;
      case "clear":
        data.samples = [];
        data.baseline = value;
        break;
      case "points":
      case "history":
        data.last = at;
        // copy points so seeking back doesnt mutate the log
        for (const point of value) data.samples.push({ ...point });
        if (data.samples.length > 1000)
          data.samples.splice(0, data.samples.length - 1000);
        break;
      case "label": {
        const p = data.samples.at(-1);
        if (p) p.label = value;
        break;
      }
      case "pose":
        Object.assign(pose, value);
        break;
    }
  }
  if (Object.keys(delta).length) useStation.setState(delta);
}
function jump(ms: number) {
  playing = false;
  seek(ms);
}
function play() {
  if (!duration) return;
  if (playing) {
    playing = false;
    return;
  }
  if (t.at >= duration) seek(0);
  anchor = performance.now() - t.at;
  playing = true;
}
async function open(file: File) {
  playing = false;
  try {
    const lines = (await file.text()).trim().split(/\r?\n/);
    const header = JSON.parse(lines.shift()!);
    if (header.format !== "lockbox-take-1") throw Error();
    const list: Entry[] = [];
    let full = false,
      lost = 0;
    for (const line of lines) {
      let e;
      try {
        e = JSON.parse(line);
      } catch {
        if (line === lines.at(-1)) break;
        throw Error();
      }
      if ("complete" in e) {
        full = e.complete;
        lost = e.lost;
        continue;
      }
      if (e.at == null) continue;
      if (!Number.isFinite(e.at) || e.at < (list.at(-1)?.at ?? 0))
        throw Error();
      if (e.kind !== "bridge") list.push(e);
    }
    if (
      list[0]?.kind !== "initial" ||
      !list[0].value?.s ||
      !list.some((e) => e.kind === "points")
    )
      throw Error();
    t.wall = header.wall;
    entries = list;
    index = 0;
    duration = list.at(-1)!.at;
    for (const e of entries) {
      if (["initial", "history", "clear"].includes(e.kind)) e.at = 0;
      else break;
    }
    marks = entries.filter(
      (e) =>
        e.kind === "marker" ||
        e.kind === "action" ||
        e.kind === "click" ||
        e.kind === "key",
    );
    marks.push(...syncPeaks(entries));
    marks.sort((a, b) => a.at - b.at);
    const end = list.at(-1)!;
    t.message =
      (!full || end.kind !== "end" ? "Incomplete · " : "") +
      file.name +
      (lost ? " · " + lost + " lost" : "") +
      (end.value?.gaps ? " · " + end.value.gaps + " boundaries" : "");
    seek(0);
  } catch {
    t.message = "Unable to read take · choose a workstation take JSONL file";
  }
}
export function Film() {
  const [, update] = useState(0);
  const picker = useRef<HTMLInputElement>(null);
  const s = useStation((v) => v.s);
  useEffect(() => {
    if (!review) {
      const cancel = capture();
      const timer = setInterval(() => update((n) => n + 1), 100);
      return () => {
        cancel();
        clearInterval(timer);
      };
    }
    let id = 0;
    function tick() {
      if (playing) seek(performance.now() - anchor);
      id = requestAnimationFrame(tick);
    }
    const timer = setInterval(() => update((n) => n + 1), 60);
    tick();
    function key(e: KeyboardEvent) {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLSelectElement
      )
        return;
      if (![" ", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (e.key === " ") play();
      else
        jump(
          ((Math.round((t.at * 30) / 1000) + (e.key === "ArrowLeft" ? -1 : 1)) *
            1000) /
            30,
        );
    }
    window.addEventListener("keydown", key, true);
    const api = {
      seek: jump,
      play,
      pause: () => {
        playing = false;
      },
      get duration() {
        return duration;
      },
      get time() {
        return t.at;
      },
    };
    Object.assign(window, { lockboxTake: api });
    return () => {
      cancelAnimationFrame(id);
      clearInterval(timer);
      window.removeEventListener("keydown", key, true);
    };
  }, []);
  return (
    <div className="film">
      {review ? (
        <>
          <strong>Offline replay</strong>
          <input
            ref={picker}
            hidden
            type="file"
            accept=".jsonl"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void open(f);
              e.target.value = "";
            }}
          />
          <button onClick={() => picker.current?.click()}>Open take</button>
          <button onClick={play}>{playing ? "Pause" : "Play"}</button>
          <output>
            {(t.at / 1000).toFixed(3)} / {(duration / 1000).toFixed(3)} s
          </output>
          <input
            type="range"
            aria-label="Playback position"
            min={0}
            max={duration}
            step="any"
            value={t.at}
            onChange={(e) => jump(Number(e.target.value))}
          />
          <select
            aria-label="Markers and actions"
            value=""
            onChange={(e) => jump(Number(e.target.value))}
          >
            <option value="" disabled>
              Markers & actions
            </option>
            {marks.map((m, i) => (
              <option key={i} value={m.at}>
                {(m.at / 1000).toFixed(3)}s ·{" "}
                {m.kind === "marker" ? "Mark " : ""}
                {m.kind === "click" ? m.value.label : m.value}
              </option>
            ))}
          </select>
        </>
      ) : (
        <>
          <button onClick={toggle} disabled={t.busy}>
            {t.recording ? "Stop & save" : "Record take"} · F8
          </button>
          <button onClick={marker} disabled={!t.recording}>
            Mark · F9 ({t.markers})
          </button>
          <strong>
            {s.source === "serial"
              ? s.streaming
                ? "Serial live"
                : "No stream"
              : s.source}
          </strong>
          <output>
            {t.recording
              ? "REC " +
                ((performance.now() - t.start) / 1000).toFixed(1) +
                " s · "
              : ""}
            {t.samples} samples · {t.gaps} boundaries
          </output>
        </>
      )}
      <span title={t.message}>{t.message || "workstation/takes"}</span>
    </div>
  );
}
