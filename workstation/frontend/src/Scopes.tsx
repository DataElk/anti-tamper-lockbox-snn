import { useEffect, useRef } from "react";
import { data, names, tare, useStation } from "./store";
import { review, transport } from "./take";
import { Icon, accelerated } from "./Hardware";

const colors = [
  "#D99B52",
  "#B78449",
  "#6FAFD4",
  "#6096B6",
  "#76B59C",
  "#639A85",
];
const channels = ["X+", "X−", "Y+", "Y−", "Z+", "Z−"];
const units = ["X", "Y", "Z"];
const grid = "#1c1e22";
const delta = (v: number[], a: number) => (v[a] - data.baseline[a]) * 0.0039;
const clamp = (value: number) => Math.max(-1, Math.min(1, value));

// both plots share the same 4 second window
function frame(now: number, width: number) {
  const shift =
    useStation.getState().s.source === "serial"
      ? 8
      : Math.min(8, Math.max(0, (now - data.last) / 5));
  const end = Math.max(0, data.samples.length - 8 + shift);
  const stop = Math.floor(end),
    start = Math.max(0, stop - 801);
  const left = 46,
    right = width - 18,
    dx = (right - left) / 800;
  const x = (i: number) => right + (i - end + 1) * dx;
  const hover = data.cursor >= left && data.cursor <= right;
  const idx = hover
    ? Math.min(stop - 1, Math.round(end - 1 + (data.cursor - right) / dx))
    : stop - 1;
  return { stop, start, left, right, hover, idx, x };
}
type Frame = ReturnType<typeof frame>;

function plot(canvas: HTMLCanvasElement, raster: boolean, f: Frame) {
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  if (!w || !h) return;
  const dpr = Math.max(window.devicePixelRatio || 1, 2);
  const c = canvas.getContext("2d")!;
  const backingWidth = Math.round(w * dpr),
    backingHeight = Math.round(h * dpr);
  if (
    canvas.width !== backingWidth ||
    canvas.height !== backingHeight ||
    canvas.dataset.dpr !== String(dpr)
  ) {
    canvas.width = backingWidth;
    canvas.height = backingHeight;
    canvas.dataset.dpr = String(dpr);
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.font = '11.5px "Segoe UI", sans-serif';
  }
  c.clearRect(0, 0, w, h);
  c.lineWidth = 1;
  c.lineCap = "butt";
  const { left, right, start, stop, hover, idx, x } = f;
  const t = raster ? 20 : 10,
    b = h - 19,
    mid = (t + b) / 2,
    dy = (b - t) / 6;
  const row = (i: number) => t + (i + 0.5) * dy;
  const y = (v: number) => mid - (clamp(v) * (b - t)) / 2;
  const { samples, cursor } = data;
  // snap thin grid lines onto half pixels so they stay crisp
  const snap = (p: number) => Math.round(p * dpr) / dpr;
  const center = (p: number) => Math.floor(p) + 0.5;
  function line(a: number, j: number, u: number, k: number, color: string) {
    c.beginPath();
    c.lineWidth = 1;
    c.lineCap = "butt";
    c.strokeStyle = color;
    c.moveTo(center(a), center(j));
    c.lineTo(center(u), center(k));
    c.stroke();
  }
  function label(
    text: string,
    px: number,
    py: number,
    color: string,
    align: CanvasTextAlign = "left",
  ) {
    c.fillStyle = color;
    c.textAlign = align;
    c.fillText(text, snap(px), snap(py));
  }
  function marker(text: string, px: number, color: string, background: string) {
    const size = Math.ceil(c.measureText(text).width) + 10;
    px = Math.round(Math.max(left, Math.min(right - size, px - size / 2)));
    c.fillStyle = background;
    c.fillRect(px, 1, size, 16);
    c.fillStyle = color;
    c.fillRect(px, 1, 2, 16);
    label(text, px + 6, 13, color);
  }

  for (let i = 0; i <= 40; i++) {
    const a = left + (i * (right - left)) / 40;
    if (i % 5 === 0) {
      line(a, t, a, b, grid);
      label(
        i === 40 ? "0 s" : ((i - 40) / 10).toFixed(1) + " s",
        a,
        h - 4,
        "#8E959F",
        "center",
      );
    }
    line(a, b, a, b + (i % 5 ? 3 : 5), "#636A73");
  }
  if (raster) {
    for (let i = 0; i <= 6; i++)
      line(left, t + i * dy, right, t + i * dy, grid);
    channels.forEach((text, i) =>
      label(text, 23, row(i) + 4, colors[i], "center"),
    );
  } else {
    for (const v of [-1, -0.5, 0, 0.5, 1]) {
      line(left, y(v), right, y(v), v === 0 ? "#383a3b" : grid);
      label(v.toFixed(1), left - 8, y(v) + 4, "#8E959F", "right");
    }
    for (const v of [0.25, -0.25])
      for (let a = left; a < right; a += 9)
        line(a, y(v), Math.min(right, a + 4), y(v), "#705532");
  }
  c.save();
  c.beginPath();
  c.rect(left, 0, right - left + 1, b + 1);
  c.clip();
  if (!raster) {
    // break the line across clip gaps
    c.lineWidth = 1.35;
    c.lineCap = "round";
    c.lineJoin = "round";
    for (let a = 0; a < 3; a++) {
      c.strokeStyle = colors[2 * a];
      c.beginPath();
      for (let i = start; i < stop; i++) {
        const ordinate = y(delta(samples[i].v, a));
        if (i === start || samples[i].boundary) c.moveTo(x(i), ordinate);
        else c.lineTo(x(i), ordinate);
      }
      c.stroke();
    }
  }
  for (let i = start; i < stop; i++) {
    const { boundary, edge, v, label: pred } = samples[i];
    const px = x(i);
    if (boundary) line(px, t, px, b, "#42464B");
    if (edge != null) {
      line(px, t, px, b, "#8E959F");
      if (!raster)
        marker(edge ? "SW3 open" : "SW3 closed", px, "#D6DAE0", "#303030");
    }
    if (!raster) continue;
    for (let j = 0; j < 6; j++)
      if (v[3] & (1 << j)) {
        line(px, row(j) - dy * 0.35, px, row(j) + dy * 0.35, colors[j]);
      }
    if (pred !== undefined && px > left + 4)
      marker(
        names[pred],
        px - 34,
        pred === 2 || pred === 3 ? "#D49B4B" : "#76B59C",
        "#272727",
      );
  }
  c.restore();
  if (hover) {
    line(cursor, t, cursor, b, "#8E959F");
    marker((idx - stop + 1) * 5 + " ms", cursor, "#D6DAE0", "#3a3a3a");
  }
  const value = samples[idx]?.v;
  if (!raster && value)
    for (let axis = 0; axis < 3; axis++) {
      c.fillStyle = colors[axis * 2];
      c.beginPath();
      c.arc(
        hover ? cursor : right,
        y(delta(value, axis)),
        hover ? 3 : 2,
        0,
        2 * Math.PI,
      );
      c.fill();
    }
}

function setValue(el: HTMLElement, text: string) {
  if (el.textContent !== text) el.textContent = text;
}

// clamp bars at plus minus 64 while text shows exact value
function readouts(idx: number, xyz: HTMLElement[], meters: HTMLElement[]) {
  const samples = data.samples,
    value = samples[idx]?.v;
  xyz.forEach((el, a) => {
    const v = value ? delta(value, a) : 0;
    setValue(el, value ? (v < 0 ? "" : "+") + v.toFixed(3) : "—");
  });
  meters.forEach((el, j) => {
    const v = value?.[4 + j];
    let high = 0,
      low = 0;
    for (let i = idx; i >= 0 && i > idx - 200; i--) {
      const n = samples[i].v[4 + j];
      high = Math.max(high, n);
      low = Math.min(low, n);
      if (samples[i].boundary) break;
    }
    const level = (n: number) => 50 * clamp(n / 64) + "%";
    el.style.setProperty("--positive", level(Math.max(0, v ?? 0)));
    el.style.setProperty("--negative", level(Math.max(0, -(v ?? 0))));
    el.style.setProperty("--high", level(high));
    el.style.setProperty("--low", level(-low));
    el.classList.toggle("peak-positive", high > 0);
    el.classList.toggle("peak-negative", low < 0);
    setValue(el.querySelector("output")!, v === undefined ? "—" : String(v));
  });
}

export function Scopes() {
  const accel = useRef<HTMLCanvasElement>(null!),
    raster = useRef<HTMLCanvasElement>(null!);
  const { s, result, online } = useStation();
  const fpga = accelerated(s, online);
  useEffect(() => {
    const xyz = Array.from(
      accel.current.parentElement!.querySelectorAll<HTMLElement>("output"),
    );
    const meters = Array.from(
      raster.current.parentElement!.querySelectorAll<HTMLElement>(".meter"),
    );
    let id = 0;
    function draw(now: number) {
      const f = frame(review ? transport.at : now, accel.current.clientWidth);
      plot(accel.current, false, f);
      plot(raster.current, true, f);
      readouts(f.idx, xyz, meters);
      id = requestAnimationFrame(draw);
    }
    id = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(id);
  }, []);
  const cursor = {
    onPointerMove: (e: React.PointerEvent) =>
      (data.cursor = e.clientX - e.currentTarget.getBoundingClientRect().left),
    onPointerLeave: () => (data.cursor = -1),
  };
  return (
    <>
      <section className="scope">
        <header>
          <Icon kind="wave" />
          <h2>Acceleration</h2>
          <span className="legend">
            {units.map((u, i) => (
              <i key={u} style={{ color: colors[i * 2] }}>
                {u}
              </i>
            ))}
          </span>
          <small className="amber">INT1 ±0.25 g</small>
          <small>SW3</small>
          <span className="end">
            {s.source === "serial"
              ? s.streaming
                ? ""
                : s.ports.includes("c3")
                  ? "Clip time · "
                  : "No XYZ · "
              : ""}
            {s.deskFresh && s.desk?.power_uw != null
              ? (s.desk.power_uw / 1000).toFixed(1) + " mW · "
              : ""}
            200 Hz
          </span>
          <button onClick={tare} title="Tare display (R)">
            <Icon kind="tare" />
            Tare
          </button>
        </header>
        <div className="plot">
          <canvas
            aria-label="Acceleration relative to tare"
            {...cursor}
            ref={accel}
          />
          <div className="xyz">
            {units.map((u, a) => (
              <div key={u} style={{ color: colors[2 * a] }}>
                <b>{u}</b>
                <output aria-live="off" aria-label={u + " acceleration in g"}>
                  —
                </output>
                <span>g</span>
              </div>
            ))}
          </div>
        </div>
      </section>
      <section className="scope raster">
        <header>
          <Icon kind="spikes" />
          <h2>SNN Spike Raster</h2>
          <small>Δ {s.fpga?.theta ?? 64} LSB</small>
          <span className="decoded">
            {result
              ? result.pred == null
                ? "Abstain"
                : names[result.pred]
              : "Waiting"}
          </span>
          <span className="end">
            {fpga
              ? s.fpga?.port +
                " · " +
                (s.fpga?.rtt != null
                  ? s.fpga.cycles + " cyc · " + s.fpga.rtt + " ms UART · "
                  : "") +
                "Host trace"
              : s.fpga
                ? "SNN preview · Extra Trees detection"
                : "Host SNN · Bank 0"}
          </span>
        </header>
        <div className="plot">
          <canvas aria-label="Spike channels" {...cursor} ref={raster} />
          <div className="meter-bank">
            <div className="meter-label">
              Vmem<span>TH 64</span>
            </div>
            {Array.from({ length: 4 }, (_, i) => (
              <div className="meter" key={i}>
                <div className="slot">
                  <i />
                  <i />
                  <span />
                </div>
                <span>V{i}</span>
                <output aria-live="off" aria-label={"V" + i + " potential"}>
                  —
                </output>
              </div>
            ))}
          </div>
        </div>
      </section>
    </>
  );
}
