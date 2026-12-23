import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "@fontsource/ibm-plex-mono/latin-500.css";
import "./style.css";
const Viewport = lazy(() =>
  import("./Viewport").then((m) => ({ default: m.Viewport })),
);
import { Scopes } from "./Scopes";
import {
  connect,
  send,
  tare,
  toggleLatch,
  sourceNames,
  setMount,
  useStation,
} from "./store";

import { openingStyles, CapturePanel, type Method } from "./Capture";
import { Hardware, Icon, accelerated } from "./Hardware";
import { MenuBar, Help } from "./Menu";
import { Phone } from "./Phone";
import { Film } from "./Film";
import { filming, review } from "./take";
import { mounts } from "./mount";

function StatusBar({ capture }: { capture: boolean }) {
  const { s, online } = useStation();
  const serial = online && s.source === "serial";
  const devices = activePorts(s);
  const mode = {
    mock: "Simulated",
    serial: s.ports.length ? "Live serial" : "Serial disconnected",
    golden: "Golden replay",
    file: "Clip replay",
  }[s.source];
  const engine = s.fpga
    ? accelerated(s, online)
      ? "SNN"
      : "Extra Trees (PC)"
    : s.trained
      ? "Host Extra Trees"
      : "Host SNN";
  return (
    <footer className="workstation-status" aria-label="Workstation status">
      <span className={online ? "connected" : "disconnected"}>
        <i aria-hidden="true" />
        {online ? "Bridge connected" : "Bridge offline"}
      </span>
      <span>
        COM <b>{devices || "Disconnected"}</b>
      </span>
      <span>
        Sample rate{" "}
        <b>
          {serial && !s.streaming && !s.ports.includes("c3")
            ? "200 Hz · No XYZ"
            : "200 Hz"}
        </b>
      </span>
      <span>
        {s.fpga?.verified && s.fpga.hybrid ? "Accelerator" : "Detection"}{" "}
        <b>{online ? engine : "—"}</b>
      </span>
      <span className="status-mode">
        {s.active && <strong>Recording</strong>}
        {capture ? "Dataset Capture" : "Live Demo"}{" "}
        <b className={online && s.source === "mock" ? "simulated" : ""}>
          {online ? mode : "Offline"}
        </b>
      </span>
    </footer>
  );
}

async function openClip(file: File) {
  try {
    if (file.size > 65536) throw Error();
    const clip = JSON.parse(await file.text());
    if (!useStation.getState().s.active)
      send("source", {
        name: "file",
        xyz: clip.xyz,
        sw3: clip.sw3,
        sw3_levels: clip.sw3_levels,
        rate: clip.sample_rate_hz,
      });
  } catch {
    useStation.setState({ error: "Invalid clip file" });
  }
}

function activePorts(s: { c3_port: string | null; s3_port: string | null }) {
  return [s.c3_port && "C3 " + s.c3_port, s.s3_port && "S3 " + s.s3_port]
    .filter(Boolean)
    .join(" / ");
}

function Settings({ close }: { close: () => void }) {
  const { s, available, mount } = useStation();
  const activeC3 = s.c3_port ?? "";
  const activeS3 = s.s3_port ?? "";
  const preferredS3 = s.connected ? activeS3 : (s.saved_s3_port ?? "");
  const [c3, C3] = useState(activeC3);
  const [s3, S3] = useState(preferredS3);
  const ports = [
    ...new Set([...available, activeC3, activeS3].filter(Boolean)),
  ];
  const unchanged = s.connected && c3 === activeC3 && s3 === activeS3;
  const missing = !!s3 && !ports.includes(s3);
  const disconnect = s.connected && (unchanged || (!c3 && !s3));
  useEffect(() => {
    send("ports");
  }, []);
  useEffect(() => {
    C3(activeC3);
    S3(preferredS3);
  }, [activeC3, preferredS3, available]);
  function source(name: string, extra = {}) {
    send("source", { name, ...extra });
    close();
  }
  return (
    <div className="shade" onClick={close}>
      <div
        className="settings"
        role="dialog"
        aria-label="Settings"
        onClick={(e) => e.stopPropagation()}
      >
        <header>
          <h2>Source settings</h2>
          <button className="end" onClick={close}>
            Close · Esc
          </button>
        </header>
        <p>
          {s.connected
            ? "Connected · " + activePorts(s)
            : "Serial disconnected · " + sourceNames[s.source]}
        </p>
        {s.fpga && (
          <details>
            <summary>Detection details</summary>
            <p>
              {s.fpga.verified
                ? s.fpga.hybrid
                  ? "The Tang runs the SNN. Extra Trees on the PC combines spike counts, spike patterns and motion features for the final decision."
                  : "The Tang SNN supplies the final decision."
                : "Extra Trees runs on the PC. The SNN graph is a preview only."}
            </p>
          </details>
        )}
        <div className="row">
          <button onClick={() => source("mock")}>Mock telemetry</button>
          <button onClick={() => source("golden")}>Golden-Clip Replay</button>
        </div>
        <label>
          Replay saved clip · JSON
          <input
            type="file"
            accept=".json"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                close();
                void openClip(file);
              }
            }}
          />
        </label>
        <label>
          C3 dataset port
          <select value={c3} onChange={(e) => C3(e.target.value)}>
            <option value="">Disconnected</option>
            {ports.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
        <label>
          S3 receiver port
          <select value={s3} onChange={(e) => S3(e.target.value)}>
            <option value="">Disconnected</option>
            {missing && (
              <option value={s3} disabled>
                {s3} (unavailable)
              </option>
            )}
            {ports.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
        <label>
          Sensor Mounting
          <select
            value={mount}
            disabled={s.active}
            onChange={(e) => setMount(mounts[e.currentTarget.selectedIndex])}
          >
            {mounts.map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
        </label>
        <p>
          C3 115200 baud · S3 230400 baud. Current source ·{" "}
          {sourceNames[s.source]}
        </p>
        <div className="row">
          <button onClick={() => send("ports")}>Refresh ports</button>
          <button
            className="primary"
            disabled={!disconnect && ((!c3 && !s3) || c3 === s3 || missing)}
            onClick={() => {
              if (disconnect) {
                send("disconnect");
                close();
              } else source("serial", { c3, s3 });
            }}
          >
            {disconnect ? "Disconnect" : "Connect serial"}
          </button>
        </div>
      </div>
    </div>
  );
}

function App() {
  const { s, online, error } = useStation();
  const [help, setHelp] = useState(false);
  const clipPicker = useRef<HTMLInputElement>(null);
  const [capture, mode] = useState(false),
    [settings, dialog] = useState(false);
  const [session, S] = useState("lock-01"),
    [label, L] = useState(0),
    [duration, D] = useState(30);
  const [method, setMethod] = useState<Method>("guided");
  const [styleIndex, setStyleIndex] = useState(0);
  const opening = method === "opening";
  const style = openingStyles[styleIndex][0];
  const [target, setTarget] = useState(20);
  const test = s.source === "mock",
    serial = s.source === "serial",
    guided = method !== "timed",
    practice = method === "practice";
  const valid = /^[a-z0-9][a-z0-9_-]{0,63}$/.test(session);
  const synced = s.counted_session === session && practice === s.practice;
  const canUndo = opening
    ? !!(online && !s.active && s.opening?.undo === style)
    : !!s.saved && synced && s.run_label === label && (!s.active || guided);
  const can = opening
    ? !!(
        online &&
        (s.active ||
          (serial &&
            s.streaming &&
            !s.c3_port &&
            s.opening &&
            s.opening.counts[styleIndex] < 20))
      )
    : online &&
      (s.active ||
        (valid &&
          synced &&
          (test ||
            (serial && (s.streaming || (!guided && s.ports.includes("c3"))))) &&
          (!guided ||
            (target <= 999 &&
              Number.isInteger(target) &&
              target > s.counts[label]))));
  useEffect(() => {
    if (!online || !capture || s.active) return;
    if (opening) {
      send("opening_inventory");
      return;
    }
    if (!valid) return;
    const t = setTimeout(() => send("inventory", { session, practice }), 130);
    return () => clearTimeout(t);
  }, [
    capture,
    opening,
    session,
    valid,
    online,
    s.source,
    s.active,
    practice,
    s.s3_port,
    s.c3_port,
  ]);
  function toggle() {
    if (opening && can) {
      send(s.active ? "halt" : "opening_start", { style });
      return;
    }
    if (can)
      send(s.active ? "halt" : "start", {
        session,
        label,
        duration,
        guided,
        practice,
        target,
      });
  }
  function undo() {
    if (opening && canUndo) {
      send("opening_discard", { style });
      return;
    }
    if (canUndo) send(s.active ? "undo" : "discard");
  }
  function replay() {
    if (!s.active)
      send("source", { name: s.source === "golden" ? "mock" : "golden" });
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (review || e.repeat || help || e.defaultPrevented) return;
      if (
        (e.target as Element)?.closest?.('[role="menubar"]') &&
        (e.key === " " || e.key === "Enter")
      )
        return;
      if (e.key === "Escape") dialog(false);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (!s.active) dialog(!settings);
        return;
      }
      if (
        settings ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLSelectElement
      )
        return;
      if (capture && e.code === "Space") {
        e.preventDefault();
        toggle();
      }
      if (capture && e.key === "Backspace" && canUndo) {
        e.preventDefault();
        undo();
      }
      if (capture && !s.active && opening && /^[asdfj]$/i.test(e.key)) {
        setStyleIndex("asdfj".indexOf(e.key.toLowerCase()));
        return;
      }
      if (capture && !s.active && !opening && /^[asdf]$/i.test(e.key))
        L("asdf".indexOf(e.key.toLowerCase()));
      if (e.key === "1" && !s.active) mode(false);
      if (e.key === "2") mode(true);
      if (e.key.toLowerCase() === "r") tare();
      if (e.key.toLowerCase() === "g") replay();
      if (e.key.toLowerCase() === "l") toggleLatch();
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });
  return (
    <main inert={review}>
      <MenuBar
        menus={[
          {
            label: "File",
            items: [
              {
                label: "Open saved clip…",
                run: () => clipPicker.current?.click(),
                disabled: s.active,
              },
              {
                label: "Golden replay",
                shortcut: "G",
                run: replay,
                checked: s.source === "golden",
                disabled: s.active,
              },
            ],
          },
          {
            label: "View",
            items: [
              {
                label: "Live Demo",
                shortcut: "1",
                run: () => mode(false),
                checked: !capture,
                disabled: s.active,
              },
              {
                label: "Dataset Capture",
                shortcut: "2",
                run: () => mode(true),
                checked: capture,
              },
              { label: "Tare acceleration", shortcut: "R", run: tare },
            ],
          },
          {
            label: "Hardware",
            items: [
              {
                label: "Source settings…",
                shortcut: "Ctrl+K",
                run: () => dialog(true),
                disabled: s.active,
              },
              ...(s.fpga
                ? [
                    {
                      label: "Use PC detection · Extra Trees",
                      checked: s.fpga.pcOnly,
                      disabled: !online || s.active,
                      run: () =>
                        send("pc_detection", { enabled: !s.fpga?.pcOnly }),
                    },
                    {
                      label: "Reconnect Tang",
                      disabled: !online || s.active || s.fpga.verified,
                      run: () => send("pc_detection", { enabled: false }),
                    },
                  ]
                : []),
              {
                label: "Force Locked",
                shortcut: "L",
                checked: s.sw3_override,
                run: toggleLatch,
                disabled: !online || s.active,
              },
              {
                label: "Mock telemetry",
                run: () => send("source", { name: "mock" }),
                checked: test,
                disabled: s.active,
              },
            ],
          },
          {
            label: "Capture",
            items: [
              {
                label: "Show capture panel",
                run: () => mode(true),
                shortcut: "2",
              },
              {
                label: s.active ? "Halt capture" : "Start capture",
                run: toggle,
                shortcut: "Space",
                disabled: !capture || !can,
              },
              {
                label: "Discard last clip",
                run: undo,
                shortcut: "Backspace",
                disabled: !capture || !canUndo,
              },
            ],
          },
          {
            label: "Help",
            items: [{ label: "Workstation help", run: () => setHelp(true) }],
          },
        ]}
      />
      {!settings && (
        <input
          hidden
          ref={clipPicker}
          type="file"
          accept=".json"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void openClip(file);
          }}
        />
      )}
      <nav aria-label="Hardware toolbar">
        <Hardware />
        <div className="switch">
          <button
            disabled={s.active}
            aria-pressed={!capture}
            onClick={() => mode(false)}
          >
            Live Demo
          </button>
          <button aria-pressed={capture} onClick={() => mode(true)}>
            Dataset Capture
          </button>
        </div>

        <button
          disabled={s.active}
          className="replay"
          title="Golden-Clip Replay (G)"
          aria-label="Golden-Clip Replay"
          aria-pressed={s.source === "golden"}
          onClick={replay}
        >
          <Icon kind="replay" /> <span>Golden replay</span>
        </button>
        <button
          disabled={s.active}
          title="Settings (Ctrl+K)"
          onClick={() => dialog(true)}
        >
          <Icon kind="settings" /> Settings
        </button>
      </nav>
      <article>
        <Suspense fallback={<section>Loading CAD…</section>}>
          <Viewport />
        </Suspense>
        <Scopes />
      </article>
      <aside className={capture ? "capture" : ""}>
        {!capture ? (
          <Phone />
        ) : (
          <CapturePanel
            session={session}
            setSession={S}
            label={label}
            select={L}
            styleIndex={styleIndex}
            setStyleIndex={setStyleIndex}
            method={method}
            setMethod={setMethod}
            duration={duration}
            setDuration={D}
            target={target}
            setTarget={setTarget}
            toggle={toggle}
            undo={undo}
            can={can}
            canUndo={canUndo}
          />
        )}
      </aside>
      <StatusBar capture={capture} />
      {settings && <Settings close={() => dialog(false)} />}
      {help && <Help close={() => setHelp(false)} />}
      {error && (
        <button
          className="error"
          onClick={() => useStation.setState({ error: "" })}
        >
          {error} · Dismiss
        </button>
      )}
    </main>
  );
}
if (!review) connect();
createRoot(document.getElementById("root")!).render(
  <>
    <App />
    {(filming || review) && <Film />}
  </>,
);
