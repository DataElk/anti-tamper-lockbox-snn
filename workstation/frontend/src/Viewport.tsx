import { Canvas, useFrame } from "@react-three/fiber";
import { Suspense, useRef, useState } from "react";
import * as T from "three";
import { useStation, toggleLatch } from "./store";
import { Assembly, Disc } from "./Assembly";
import { Icon } from "./Hardware";
import { motion, type Contact } from "./motion";
import { pose, review, record, transport } from "./take";

const home = [0.61, 0.43, 1];
const view = [...home],
  target = [...home];

function Camera() {
  const lift = useRef(0);
  useFrame(({ camera, size }, dt) => {
    target.forEach((v, i) => (view[i] = T.MathUtils.damp(view[i], v, 19, dt)));
    const [az, el, zoom] = review ? pose.camera : view;
    lift.current = T.MathUtils.damp(
      lift.current,
      useStation.getState().s.latch === true ? 1 : 0,
      17,
      dt,
    );
    if (review) lift.current = pose.lift;
    else if (transport.recording) {
      pose.camera = view;
      pose.lift = lift.current;
    }
    const center = 0.038 + 0.041 * lift.current;
    camera.position.set(
      Math.sin(az) * Math.cos(el) * 0.38,
      center + Math.sin(el) * 0.38,
      Math.cos(az) * Math.cos(el) * 0.38,
    );
    camera.lookAt(0, center, 0);
    camera.zoom =
      Math.min(
        size.height / (0.196 + 0.084 * lift.current),
        size.width / 0.32,
      ) * zoom;
    camera.updateProjectionMatrix();
  });
  return null;
}
function RigidBox({ onContact }: { onContact: (status: Contact) => void }) {
  const rig = useRef<T.Group>(null!);
  const last = useRef<Contact>("Awaiting data");
  useFrame(() => {
    if (review) {
      rig.current.position.fromArray(pose.pos);
      rig.current.quaternion.fromArray(pose.rotation);
      if (last.current !== pose.status) {
        last.current = pose.status;
        onContact(pose.status);
      }
      return;
    }
    motion.advance(performance.now());
    if (last.current !== motion.status) {
      last.current = motion.status;
      onContact(motion.status);
    }
    rig.current.position.copy(motion.position);
    rig.current.position.y += 0.03785;
    rig.current.quaternion.copy(motion.orientation).multiply(motion.recoil);
    if (transport.recording) {
      pose.pos = rig.current.position.toArray();
      pose.rotation = rig.current.quaternion.toArray();
      pose.status = motion.status;
      pose.opacity = motion.opacity;
      pose.dispersion = motion.dispersion;
      pose.reveal = motion.reveal;
    }
  }, -1);
  useFrame(() => {
    // wait until lid and camera finish before saving pose
    if (transport.recording) queueMicrotask(() => record("pose", pose));
  });
  // pivot around the box center so the lid stays aligned
  return (
    <group ref={rig} position-y={0.03785}>
      <group position-y={-0.03785}>
        <Suspense fallback={null}>
          <Assembly />
        </Suspense>
      </group>
    </group>
  );
}

function Lock({ open }: { open: boolean }) {
  return (
    <svg
      width="19"
      height="20"
      viewBox="0 0 18 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
    >
      <rect x="2" y="9" width="14" height="10" rx="2" />
      <path d={open ? "M13 9V5a4 4 0 0 0-8 0" : "M13 9V5a4 4 0 0 0-8 0V9"} />
      <path d="M9 13v3" />
    </svg>
  );
}
export function Viewport() {
  const { s, online } = useStation();
  const { latch, sw3, sw3_override: forced } = s;
  const source =
    s.source === "serial"
      ? "physical"
      : s.source === "file"
        ? "recorded"
        : "simulated";
  const level = sw3 == null ? "unknown" : sw3 ? "high" : "low";
  const drag = useRef(false);
  const [contact, setContact] = useState<Contact>("Awaiting data");
  return (
    <section className="viewport">
      <header>
        <Icon kind="spatial" />
        <h2>3D Viewport</h2>
        <button
          className="end latch-toggle"
          disabled={!online || s.active}
          onClick={toggleLatch}
          aria-pressed={forced}
          aria-keyshortcuts="L"
          title={
            s.active
              ? "Halt capture to change latch mode"
              : "L · Toggle host-only Force Locked. Does not wake the C3."
          }
        >
          {forced ? "Force Locked" : "Hardware SW3"}
          <kbd>L</kbd>
        </button>
        <button
          className="reset-view"
          onClick={() => target.splice(0, 3, ...home)}
          title="Reset camera"
        >
          Reset
        </button>
      </header>
      <div
        className="stage"
        onPointerDown={(e) => {
          drag.current = true;
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onLostPointerCapture={() => (drag.current = false)}
        onPointerMove={(e) => {
          if (drag.current) {
            target[0] -= e.movementX * 0.009;
            target[1] = T.MathUtils.clamp(
              target[1] + e.movementY * 0.009,
              0.02,
              1.57,
            );
          }
        }}
        onWheel={(e) =>
          (target[2] = T.MathUtils.clamp(
            target[2] * Math.exp(-e.deltaY * 0.001),
            0.55,
            1.7,
          ))
        }
      >
        <Canvas
          orthographic
          dpr={[1, 2]}
          camera={{
            near: 0.001,
            far: 2,
            position: [0.2, 0.25, 0.3],
            zoom: 1700,
          }}
          gl={{ antialias: true }}
          fallback={<p>WebGL 2 required for CAD view</p>}
        >
          <Camera />
          <Disc />
          <RigidBox onContact={setContact} />
        </Canvas>
      </div>

      <div
        className={
          "latch " +
          (forced ? "forced" : latch == null ? "" : latch ? "open" : "closed")
        }
      >
        <strong>
          {latch != null && <Lock open={latch} />}
          {forced
            ? "Locked · SW override"
            : latch == null
              ? "Latch unknown"
              : latch
                ? "Latch open"
                : "Latch closed"}
        </strong>
        <span>
          SW3 {source}: {level}
        </span>
      </div>
      <div className="floor-note">
        <svg
          viewBox="0 0 28 18"
          width="28"
          height="18"
          fill="none"
          stroke="currentColor"
        >
          <ellipse cx="14" cy="10" rx="13" ry="6" />
          <ellipse cx="14" cy="10" rx="8" ry="3.5" />
          <circle cx="14" cy="10" r="1.2" fill="currentColor" />
        </svg>
        {contact}
      </div>
    </section>
  );
}
