import { useStation, sourceNames } from "./store";

const paths = {
  spatial:
    "M12 2 2.5 7.3v9.4L12 22l9.5-5.3V7.3L12 2ZM2.5 7.3l9.5 5.3 9.5-5.3M12 12.6V22",
  replay: "M4 10a8 8 0 1 1 .7 6M4 4v6h6 M11 9l4 3-4 3Z",
  settings:
    "M3 7h5m4 0h9M3 17h10m4 0h4 M12 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0 M17 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0",
  tare: "M4 9a8.5 8.5 0 0 1 16 0M4 15a8.5 8.5 0 0 0 16 0M1 12h7m8 0h7M12 9v6",
  wave: "M1 13h4l3-8 4 15 4-12 2 5h5",
  spikes: "M2 9V5m4 14V9m5 1V3m0 17v-5m5 3V8m5 6V5",
  phone: "M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2ZM10 19h4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2",
  record:
    "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
};
export function Icon({ kind }: { kind: keyof typeof paths }) {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      fill="none"
      aria-hidden="true"
    >
      <path d={paths[kind]} />
    </svg>
  );
}
function Circuit({ kind }: { kind: "node" | "desk" | "fpga" }) {
  return (
    <svg
      className="circuit"
      viewBox="0 0 48 42"
      stroke="currentColor"
      fill="none"
      strokeWidth="1.45"
      strokeLinejoin="round"
      strokeLinecap="round"
      aria-hidden="true"
    >
      {kind === "node" ? (
        <>
          <path d="M3 15l18-9 24 10-18 10zM3 15v15l24 10 18-10V16M27 26v14M3 19l24 11 18-10M12 24v3l5 2v-3" />
          <path d="M30 4q7-3 14 3M32 8q4-2 8 1" stroke="var(--signal)" />
        </>
      ) : kind === "desk" ? (
        <>
          <rect x="2" y="6" width="44" height="28" rx="4" />
          <rect x="6" y="10" width="28" height="19" rx="1.5" />
          <path d="M9 20h5l3-6 5 11 3-6h6" stroke="var(--signal)" />
          <circle cx="40" cy="14" r="2.1" />
          <path d="M39 23h2m-2 4h2M10 34v2h6v-2m17 0v2h6v-2" />
        </>
      ) : (
        <>
          <rect x="9" y="6" width="30" height="30" rx="3" />
          <rect x="15" y="12" width="18" height="18" rx="1.5" />
          <circle cx="19" cy="16" r="1" fill="currentColor" />
          {[0, 90, 180, 270].map((a) => (
            <path
              key={a}
              transform={"rotate(" + a + " 24 21)"}
              d="M14 2v4m5-4v4m5-4v4m5-4v4m5-4v4"
            />
          ))}
        </>
      )}
    </svg>
  );
}
function Wire() {
  return (
    <svg
      className="wire"
      viewBox="0 0 44 16"
      stroke="currentColor"
      strokeWidth="1.5"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="3" cy="5" r="2" />
      <path d="M5 5h12q4 0 4 3t4 3h14" />
      <circle cx="41" cy="11" r="2" />
    </svg>
  );
}

// only show fpga as active when a real live check passed
export function accelerated(
  s: ReturnType<typeof useStation.getState>["s"],
  online: boolean,
) {
  return (
    online &&
    ((s.source === "serial" && s.streaming) || s.source === "file") &&
    s.fpga?.verified === true
  );
}
export function Hardware() {
  const { s, online } = useStation();
  const live = s.source === "serial";
  const ready = s.deskFresh && (s.desk?.desk_armed || s.ownerPresent);
  const fpga = accelerated(s, online);
  return (
    <>
      <span className="app-title">
        Lockbox <span>/</span> SNN
      </span>
      <div className="devices">
        <div
          className={
            "device " +
            (!online
              ? ""
              : live
                ? s.seen != null && s.seen < 2
                  ? "ready"
                  : ""
                : "sim")
          }
        >
          <Circuit kind="node" />
          <div>
            ESP32-C3
            <small>
              {!online
                ? "Offline"
                : !live
                  ? sourceNames[s.source]
                  : s.seen == null
                    ? "Awaiting data"
                    : "Seen " + s.seen + "s ago"}
            </small>
          </div>
        </div>
        <Wire />
        <div className={"device " + (ready ? "ready" : s.desk ? "fault" : "")}>
          <Circuit kind="desk" />
          <div>
            ESP32-S3
            <small>
              {s.ownerPresent
                ? "Phone · Disarmed"
                : s.deskFresh && s.desk?.phone_ap && s.desk.desk_armed
                  ? "Armed · Ch " + s.desk.channel
                  : s.deskFresh
                    ? ready
                      ? "USB · Ch " + s.desk?.channel
                      : "Radio error"
                    : s.desk
                      ? "Stale"
                      : "USB offline"}
            </small>
          </div>
        </div>
        <Wire />
        <div className={"device " + (fpga ? "ready" : "fallback")}>
          <Circuit kind="fpga" />
          <div>
            {fpga ? "FPGA SNN" : "Tang Nano 9K"}
            <small>
              {fpga
                ? "Hardware Accelerated"
                : s.fpga
                  ? "PC · Extra Trees"
                  : s.trained
                    ? "SNN preview"
                    : "Host SNN Fallback"}
            </small>
          </div>
        </div>
      </div>
    </>
  );
}
