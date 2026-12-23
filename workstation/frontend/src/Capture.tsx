import { Icon } from "./Hardware";
import { useStation } from "./store";
import "./capture.css";

export const actions = [
  ["Knock", "Tap the wall or lid once. Vary the spot and force."],
  ["Slide", "Slide 5–20 cm in one direction. Stop and leave it there."],
  [
    "Pry",
    "Rattle the locked shackle or tug the lid unevenly for half a second.",
  ],
  [
    "Saw",
    "Apply steady motor vibration for 0.6–0.9 s. Stop the motor between takes.",
  ],
];
export const openingStyles = [
  ["careful", "Careful", "Unlock slowly and lift the lid gently."],
  ["normal", "Normal", "Unlock at your usual pace."],
  ["quick", "Quick", "Unlock quickly and lift the lid."],
  ["fumble", "Fumble", "Hesitate or retry the key, then open."],
  ["reposition", "Move", "Reposition the box as you unlock it."],
] as const;
export type Method = "opening" | "guided" | "practice" | "timed";
type Props = {
  styleIndex: number;
  setStyleIndex: (i: number) => void;
  session: string;
  setSession: (v: string) => void;
  label: number;
  select: (v: number) => void;
  method: Method;
  setMethod: (v: Method) => void;
  duration: number;
  setDuration: (v: number) => void;
  target: number;
  setTarget: (v: number) => void;
  toggle: () => void;
  undo: () => void;
  can: boolean;
  canUndo: boolean;
};

export function CapturePanel(p: Props) {
  const { s, online } = useStation();
  const { session, label, method, target } = p;
  const timed = method === "timed";
  const mock = s.source === "mock";
  const practice = method === "practice";
  const matching = s.counted_session === session && s.practice === practice;
  const counts = matching ? s.counts : [0, 0, 0, 0];
  const total = counts.reduce((a, b) => a + b, 0);
  const done = !timed && counts[label] >= target;
  const last = matching && s.run_label === label ? s.last_take : null;
  const source = mock
    ? "Simulation"
    : s.streaming
      ? "S3 · " + s.s3_port
      : s.c3_port
        ? "C3 · " + s.c3_port
        : "No stream";
  const methodSelect = (
    <select
      aria-label="Capture method"
      value={method}
      onChange={(e) => {
        p.setMethod(e.target.value as Method);
        e.currentTarget.blur();
      }}
    >
      <option value="guided">Guided · motion only</option>
      <option value="opening">Normal Opening · 8 seconds</option>
      <option value="practice">Practice · excluded from training</option>
      <option value="timed">Timed · continuous windows</option>
    </select>
  );
  if (method === "opening") {
    const o = s.opening;
    const [style, name, help] = openingStyles[p.styleIndex];
    const connected =
      online && s.streaming && s.source === "serial" && !s.c3_port;
    const current = o?.style === style;
    const complete = o?.counts[p.styleIndex] === 20;
    const recording = s.active && o?.phase === "capturing";
    const time = (o?.elapsed ?? 0) / 200;
    const title = !connected
      ? "Waiting for live S3"
      : s.active
        ? recording
          ? "Open now · " + (11 - time).toFixed(1) + " s"
          : "Get ready · " + Math.max(1, Math.ceil(3 - time))
        : complete
          ? "20 saved · " + name
          : current && o?.phase === "saved"
            ? "Opening saved"
            : name + " opening";
    return (
      <>
        <header>
          <Icon kind="record" />
          <h2>Dataset Capture</h2>
          <small className="end">
            {connected ? "S3 · " + s.s3_port : "S3 only"}
          </small>
        </header>
        <div className="record guided">
          <fieldset disabled={s.active}>
            {methodSelect}
            <div className="capture-total">
              <b>Opening style</b>
              <span>{o?.counts.reduce((a, b) => a + b, 0) ?? 0} / 100</span>
            </div>
            <div className="capture-labels">
              {openingStyles.map(([key, caption], i) => (
                <button
                  key={key}
                  aria-pressed={p.styleIndex === i}
                  onClick={() => p.setStyleIndex(i)}
                >
                  <kbd>{"ASDFJ"[i]}</kbd>
                  {caption}
                  <span>{o?.counts[i] ?? 0}/20</span>
                </button>
              ))}
            </div>
          </fieldset>
          <div
            className={"take-state " + (current ? o?.phase : "")}
            aria-live="polite"
          >
            <strong>{title}</strong>
            <div>
              {!connected
                ? "Select the S3 only in Source settings."
                : s.active
                  ? recording
                    ? help
                    : "Key in hand. Wait for Open now."
                  : current && o?.reason
                    ? o.reason
                    : help}
            </div>
            {s.active && (
              <progress
                max={recording ? 8 : 3}
                value={recording ? time - 3 : time}
              />
            )}
          </div>
          <button
            disabled={!p.can}
            className={s.active ? "danger" : "primary"}
            onClick={p.toggle}
          >
            {s.active ? "Cancel take" : "Start opening"} <kbd>Space</kbd>
          </button>
          <button disabled={!p.canUndo} onClick={p.undo}>
            Discard last opening <kbd>Backspace</kbd>
          </button>
          <div className="capture-total">
            <b>3 s countdown · 8 s recording</b>
          </div>
          <small>One opening per take. Wait for Saved before relocking.</small>
          <div className="take-path">
            <span>Separate from four-class training</span>
            <small>workstation/captures/openings</small>
          </div>
        </div>
      </>
    );
  }
  const waiting = !online || (!mock && !s.streaming && !s.c3_port);
  const stage = waiting
    ? "Waiting for data"
    : s.active
      ? timed
        ? "Recording"
        : {
            settling: "Let the box settle",
            ready: "Ready · " + actions[label][0] + " now",
            capturing: "Capturing…",
            saved: "Saved · release the box",
            idle: "Arming…",
          }[s.phase]
      : done
        ? "Target reached"
        : timed
          ? "Timed capture"
          : "Paused";
  const hint = waiting
    ? "Connect the S3 receiver in Settings."
    : s.c3_port && !timed
      ? "Use Timed for direct C3, or select the S3 only."
      : done
        ? "Select another class or change session."
        : timed
          ? "Every complete window is saved, including silence."
          : s.active && s.phase === "settling"
            ? s.reason || "Keep still until Ready. One action per cue."
            : s.active && s.phase === "saved"
              ? "Return to rest now. Wait for the next Ready cue."
              : actions[label][1];
  const step = Math.max(1, ...(last?.trace ?? []));
  return (
    <>
      <header>
        <Icon kind="record" />
        <h2>Dataset Capture</h2>
        <small className={"end " + (mock || practice ? "simulated" : "")}>
          {source}
        </small>
      </header>
      <div className="record guided">
        <fieldset disabled={s.active}>
          <div className="capture-fields">
            <label>
              Session
              <input
                spellCheck={false}
                maxLength={64}
                value={session}
                onChange={(e) => p.setSession(e.target.value.toLowerCase())}
                onKeyDown={(e) => {
                  if (e.key === "Enter") e.currentTarget.blur();
                }}
              />
            </label>
            {timed ? (
              <label>
                Seconds
                <input
                  type="number"
                  min={1}
                  max={3600}
                  value={p.duration || ""}
                  onChange={(e) => p.setDuration(+e.target.value)}
                />
              </label>
            ) : (
              <label>
                Goal / class
                <input
                  type="number"
                  min={1}
                  max={999}
                  value={target || ""}
                  onChange={(e) => p.setTarget(+e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                />
              </label>
            )}
          </div>
          {methodSelect}
          <div className="capture-total">
            <b>Class</b>
            <span>
              {total}
              {timed ? "" : " / " + 4 * target} in session
            </span>
          </div>
          <div className="capture-labels">
            {actions.map(([name], i) => (
              <button
                key={name}
                aria-pressed={i === label}
                onClick={() => p.select(i)}
              >
                <kbd>{"ASDF"[i]}</kbd>
                {name}
                <span>
                  {counts[i]}
                  {!timed ? " / " + target : ""}
                </span>
              </button>
            ))}
          </div>
        </fieldset>
        <div
          className={"take-state " + (s.active ? s.phase : done ? "saved" : "")}
        >
          <strong>{stage}</strong>
          <div>{hint}</div>
          {timed && (
            <progress
              value={s.active ? Math.max(0, p.duration - s.remaining) : 0}
              max={Math.max(1, p.duration)}
            />
          )}
        </div>
        <button
          disabled={!p.can}
          className={s.active ? "danger" : "primary"}
          onClick={p.toggle}
        >
          {s.active
            ? "Halt"
            : timed
              ? "Start capture"
              : "Arm " + actions[label][0].toLowerCase()}{" "}
          <kbd>Space</kbd>
        </button>
        <button disabled={!p.canUndo} onClick={p.undo}>
          {s.active ? "Pause & discard last" : "Discard last clip"}{" "}
          <kbd>Backspace</kbd>
        </button>
        <div className="capture-total">
          <b>
            {timed
              ? s.remaining.toFixed(1) + " s left"
              : "Last take · " + actions[label][0]}
          </b>
          <span>{s.rejected} rejected</span>
        </div>
        {last ? (
          <>
            <svg
              className="take-trace"
              viewBox="0 0 254 42"
              preserveAspectRatio="none"
              aria-label="Last take absolute change"
            >
              <path d="M16 0V42" stroke="var(--warning)" />
              <polyline
                points={last.trace
                  .map((v, i) => (i + 1) * 2 + "," + (40 - (38 * v) / step))
                  .join(" ")}
                stroke="var(--normal)"
                fill="none"
                strokeWidth="1.2"
                vectorEffect="non-scaling-stroke"
              />
            </svg>
            <small>
              Peak Δ {last.peak} LSB · {last.spikes} active ticks · {last.int1}{" "}
              INT1
            </small>
          </>
        ) : (
          <small>
            {timed
              ? "128 samples · 640 ms"
              : "8 pre-onset + 120 samples · 640 ms"}
          </small>
        )}
        <div className="take-path">
          <span>
            {mock
              ? "Simulation · excluded"
              : practice
                ? "Practice · excluded"
                : "Raw sensor counts"}
          </span>
          <small>{matching ? s.destination : "Checking session…"}</small>
        </div>
      </div>
    </>
  );
}
