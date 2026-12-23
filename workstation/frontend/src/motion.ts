import { Quaternion, Vector3 } from "three";

const HZ = 200;
const PERIOD = 1000 / HZ;
const HOLD = 1.5 * HZ;
const FADE_OUT = 225;
const FADE_IN = 600;
const GAP = 160;
const UP = new Vector3(0, 0, 1); // box frame
const GRAVITY_GAIN = 1 - Math.exp(-PERIOD / 145);
const ROTATION_GAIN = 1 - Math.exp(-PERIOD / 55);
const ENERGY_GAIN = 1 - Math.exp(-PERIOD / 30);
const LIMIT = 0.002;
const FREQUENCY = 11;
const OMEGA = 2 * Math.PI * FREQUENCY;
const KICK_PERIOD = Math.round(HZ / (2 * FREQUENCY)) * PERIOD;
const DAMPING = 0.58;
const RAD = Math.PI / 180;
const DEADBAND = 0.4 * RAD;
const COS_MOVING = Math.cos(5 * RAD);
const COS_LEVEL = Math.cos(3 * RAD);

export type Contact =
  | "Awaiting data"
  | "Checking stillness"
  | "Motion detected"
  | "Estimated contact";

function smooth(value: number) {
  const t = Math.max(0, Math.min(value, 1));
  return t * t * (3 - 2 * t);
}

// time is in ms so replay stays smooth regardless of frame rate
export class BoxMotion {
  status: Contact = "Awaiting data";
  readonly position = new Vector3();
  readonly orientation = new Quaternion();
  readonly recoil = new Quaternion();
  private gravity = UP.clone();
  private direction = UP.clone();
  private candidate = new Quaternion();
  private target = new Quaternion();
  private settled = true;
  private previous = new Vector3();
  private reading = new Vector3();
  private delta = new Vector3();
  private velocity = new Vector3();
  private axis = new Vector3();
  private pending: number[][] = [];
  private next = 0;
  private lastSample = -Infinity;
  private lastImpulse = -Infinity;
  private quiet = 0;
  private energy = 0;
  private variance = 0;
  private entering = -Infinity;
  private leaving = -Infinity;
  private revealAtExit = 0;
  private ripple = false;
  reveal = 0;
  opacity = 0;
  dispersion = 0;

  reset(holdTilt = false) {
    this.pending = [];
    this.next = 0;
    this.lastSample =
      this.lastImpulse =
      this.entering =
      this.leaving =
        -Infinity;
    this.revealAtExit = this.reveal = this.dispersion = this.opacity = 0;
    if (!holdTilt) {
      this.gravity.copy(UP);
      this.direction.copy(UP);
      this.target.identity();
      this.orientation.identity();
      this.settled = true;
    }
    this.position.setScalar(0);
    this.velocity.setScalar(0);
    this.recoil.identity();
    this.status = "Awaiting data";
    this.quiet = this.energy = this.variance = 0;
    this.ripple = false;
  }

  push(rows: number[][], now: number, boundary = false) {
    // reset on gaps so jumps between clips dont look like motion
    const gap = now - (this.next + this.pending.length * PERIOD);
    if (boundary || gap > GAP || this.pending.length + rows.length > 256)
      this.reset(true);
    if (this.status === "Awaiting data") {
      this.status = "Checking stillness";
      this.next = now;
    }
    this.pending.push(...rows);
  }

  private leave(at: number, status: "Motion detected" | "Awaiting data") {
    if (this.status === "Estimated contact") {
      this.revealAtExit = smooth((at - this.entering) / FADE_IN);
      this.leaving = at;
      this.ripple = status === "Motion detected";
    }
    this.status = status;
    this.quiet = 0;
  }

  private alignGravity() {
    if (this.gravity.lengthSq() < 1e-6) return;
    this.direction.copy(this.gravity).normalize();
    const q = this.candidate.setFromUnitVectors(this.direction, UP);
    // convert quaternion into the model y up frame
    q.set(q.x, q.z, -q.y, q.w);
    // when upside down keep last tilt axis so it doesnt jitter
    if (this.direction.z < -Math.cos(RAD)) {
      const { x, z } = this.target;
      const length = Math.hypot(x, z);
      if (length > 1e-5) q.set(x / length, 0, z / length, 0);
      else q.set(1, 0, 0, 0);
    }
    if (this.direction.z > Math.cos(DEADBAND)) q.identity();
    // lock only once settled so slow tilts stay smooth
    if (this.settled && this.target.angleTo(q) < DEADBAND) return;
    this.target.copy(q);
    this.orientation.slerp(this.target, ROTATION_GAIN);
    this.settled = this.orientation.angleTo(this.target) < 0.02 * RAD;
    if (this.settled) this.orientation.copy(this.target);
  }

  private sample(row: number[], at: number) {
    // raw box frame accel so display tare never messes with tilt
    const a = this.reading.set(row[0], row[1], row[2]).multiplyScalar(0.0039);
    if (this.lastSample === -Infinity) this.previous.copy(a);
    this.lastSample = at;
    const diff = this.delta.subVectors(a, this.previous);
    this.previous.copy(a);
    const dg2 = diff.lengthSq();
    this.energy += ENERGY_GAIN * (dg2 - this.energy);
    const norm = a.length();
    const residual = a.distanceToSquared(this.gravity);
    this.variance += ENERGY_GAIN * (residual - this.variance);

    // ignore hard hits when estimating gravity tilt
    if (Math.abs(norm - 1) < 0.15 && this.energy < 0.06 ** 2) {
      this.gravity.lerp(a, GRAVITY_GAIN);
      this.alignGravity();
    }
    const cosTilt = this.direction.dot(UP);
    if (
      this.energy > 0.05 ** 2 ||
      cosTilt < COS_MOVING ||
      this.variance > 0.115 ** 2 ||
      Math.abs(norm - 1) > 0.16
    ) {
      this.leave(at, "Motion detected");
    } else if (
      this.energy < 0.018 ** 2 &&
      this.variance < 0.032 ** 2 &&
      cosTilt > COS_LEVEL &&
      Math.abs(norm - 1) < 0.06
    ) {
      this.quiet = Math.min(HOLD, this.quiet + 1);
      if (this.status !== "Estimated contact" && this.quiet === HOLD) {
        this.status = "Estimated contact";
        this.entering = at;
      }
    } else {
      this.quiet = 0;
    }

    // small 11 hz bounce on hits max one kick per half cycle
    if (dg2 > 0.07 ** 2 && at - this.lastImpulse >= KICK_PERIOD) {
      diff.set(diff.x, diff.z, -diff.y);
      this.velocity.addScaledVector(diff, -0.8).clampLength(0, 0.335);
      this.lastImpulse = at;
    }
    this.spring();
  }

  private spring() {
    // fixed 5 ms euler step in meters and seconds
    this.velocity
      .multiplyScalar(1 - (2 * DAMPING * OMEGA) / HZ)
      .addScaledVector(this.position, (-OMEGA * OMEGA) / HZ);
    this.position.addScaledVector(this.velocity, 1 / HZ).clampLength(0, LIMIT);
    const { x, y, z } = this.position;
    this.axis.set(z + 0.25 * y, 0, -x + 0.15 * y);
    const angle = Math.min(1, this.axis.length() / LIMIT) * 1.5 * RAD;
    if (angle < 1e-8) this.recoil.identity();
    else this.recoil.setFromAxisAngle(this.axis.normalize(), angle);
  }

  advance(now: number) {
    while (this.next <= now && this.pending.length) {
      this.sample(this.pending.shift()!, this.next);
      this.next += PERIOD;
    }
    if (now - this.lastSample > GAP && this.status !== "Awaiting data") {
      // stale stream means we dont know if its still
      this.leave(this.lastSample + GAP, "Awaiting data");
      this.velocity.setScalar(0);
      this.position.setScalar(0);
      this.recoil.identity();
    }
    if (this.status === "Estimated contact") {
      this.reveal = smooth((now - this.entering) / FADE_IN);
      this.opacity = this.reveal;
      this.dispersion = 0;
    } else {
      const exit = Math.min(1, (now - this.leaving) / FADE_OUT);
      this.reveal = this.revealAtExit;
      this.opacity = this.reveal * (1 - smooth(exit));
      this.dispersion = this.ripple ? exit : 0;
    }
  }
}

export const motion = new BoxMotion();
