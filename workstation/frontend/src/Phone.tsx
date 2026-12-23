import { useEffect, useState } from "react";
import { names, respond, resetPreview, useStation } from "./store";
import { Icon } from "./Hardware";
import { displayDate, review } from "./take";

function HomeMark() {
  return (
    <svg
      width="30"
      height="30"
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
    >
      <rect width="32" height="32" fill="white" rx="7.5" />
      <path
        d="M4 15L16 5l12 10M8 14v12h16V14"
        stroke="#ff9519"
        strokeWidth="3"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <path d="M11 15.5l5-4.4 5 4.4V24H11z" fill="#ffb21c" />
      <path d="M13 24v-7l3-2.5 3 2.5v7" fill="#f4831a" />
    </svg>
  );
}
function LockScreen() {
  const { phase, incident, events, s } = useStation();
  const [liveTime, setTime] = useState(displayDate());
  const now = review ? displayDate() : liveTime;
  useEffect(() => {
    const handle = setInterval(
      () => setTime(displayDate()),
      review ? 250 : 1000,
    );
    return () => clearInterval(handle);
  }, []);
  const active = phase === "threat",
    pending = phase === "alert",
    grace = phase === "grace";
  return (
    <div className={"phone " + phase}>
      <div className="glass">
        <div className="statusbar">
          <svg width="15" height="16" viewBox="0 0 16 18" fill="white">
            <rect x="2" y="7" width="12" height="10" rx="2" />
            <path
              stroke="white"
              fill="none"
              strokeWidth="2"
              d="M4 8V6a4 4 0 1 1 8 0v2"
            />
          </svg>
          <i />
          <svg width="65" height="14" viewBox="0 0 67 14" fill="currentColor">
            <path d="M0 12V9h3v3zm4.5 0V7h3v5zM9 12V4h3v8zm4.5 0V1h3v11zM21 5q8-7 16 0l-2 2q-6-5-12 0zm3 3q5-5 10 0l-2 2q-3-3-6 0zm3 3q2-2 4 0l-2 2z" />
            <rect
              x="42"
              y="2"
              width="21"
              height="10"
              rx="3"
              stroke="white"
              fill="none"
            />
            <rect x="44" y="4" width="17" height="6" rx="1.5" />
            <path d="M65 5v4q3-2 0-4" />
          </svg>
        </div>
        <div className="phone-date">
          {now.toLocaleDateString("en-US", {
            weekday: "long",
            month: "long",
            day: "numeric",
          })}
        </div>
        <div className="phone-time">
          {now.toLocaleTimeString("en-GB", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </div>
        <div className="notification" aria-live="polite">
          <div className="app-name">
            <HomeMark />
            Lockbox
            <span>
              {s.ownerPresent
                ? "Wi-Fi"
                : active
                  ? "Alarm"
                  : pending
                    ? "Alert"
                    : grace
                      ? "Grace"
                      : "Monitor"}
            </span>
          </div>
          <h1>
            {s.ownerPresent
              ? "Disarmed"
              : active
                ? "Active threat"
                : pending
                  ? "Motion Detected"
                  : grace
                    ? "Acknowledged"
                    : "Monitoring"}
          </h1>
          <p>
            {s.ownerPresent
              ? "Phone connected · Alerts paused"
              : active
                ? "Suspect activity · Alarm escalated"
                : pending
                  ? "Is this you?"
                  : grace
                    ? "15-second grace period"
                    : s.deskFresh && s.desk?.phone_ap && s.desk.desk_armed
                      ? "Armed · Phone disconnected"
                      : "Waiting for motion alerts"}
          </p>
          {incident?.pred != null && (
            <div className="details">
              <div>
                Predicted method<strong>{names[incident.pred]}</strong>
              </div>
              <div>
                {incident.origin === "SNN" ? "Accelerator" : "Inference source"}
                <strong>{incident.origin}</strong>
              </div>
            </div>
          )}
          {active && (
            <div className="timeline">
              {events
                .slice(0, 2)
                .reverse()
                .map(({ timestamp, event }, i) => (
                  <div key={i}>
                    <time>{timestamp}</time>
                    {event}
                  </div>
                ))}
            </div>
          )}
          {(pending || active) && (
            <div className="actions">
              <button onClick={() => respond("grace")}>Yes, It's Me</button>
              {!active && (
                <button className="escalate" onClick={() => respond("threat")}>
                  Escalate Alarm
                </button>
              )}
            </div>
          )}
        </div>
        <div className="swipe" />
      </div>
    </div>
  );
}
export function Phone() {
  const { events, phase, s } = useStation();
  return (
    <>
      <section className="simulator">
        <header>
          <Icon kind="phone" />
          <h2>Device Simulator</h2>
          <small className="end">
            {s.deskFresh && s.ports.includes("s3") ? "S3 USB" : "Local"}
          </small>
        </header>
        <div className="preview-tools">
          <span>iOS Alert Preview</span>
          <button
            onClick={resetPreview}
            disabled={phase === "quiet"}
            title="Reset the simulated alert"
          >
            Reset
          </button>
        </div>
        <div className="phone-area">
          <LockScreen />
        </div>
      </section>
      <section className="ledger">
        <header>
          <Icon kind="clock" />
          <h2>Event Log</h2>
        </header>
        <div className="log-scroll">
          <table aria-label="Event log">
            <thead>
              <tr>
                <th>Time</th>
                <th>Event</th>
                <th>Source</th>
              </tr>
            </thead>
            <tbody>
              {events.map(({ timestamp, event, source }, i) => (
                <tr key={i}>
                  <td>
                    <time>{timestamp}</time>
                  </td>
                  <td title={event}>{event}</td>
                  <td
                    title={
                      source === "SNN accelerator"
                        ? "SNN accelerator · Extra Trees decision"
                        : source
                    }
                  >
                    {source}
                  </td>
                </tr>
              ))}
              {!events.length && (
                <tr>
                  <td colSpan={3}>Waiting for events</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
