// run with node --test workstation/tests/motion.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { BoxMotion } from "../frontend/src/motion.ts";

const rest = [0, 0, 256];
const impact = [130, -72, 318];
const deg = (q) => (2 * Math.acos(Math.min(1, q.w)) * 180) / Math.PI;

function bench() {
  const motion = new BoxMotion();
  let t = 0;
  function feed(count, row = rest) {
    for (let i = 0; i < count; i++) {
      motion.push([row], t);
      motion.advance(t);
      t += 5;
    }
  }
  return { motion, feed };
}

test("1.5 seconds of measured quiet, 600 ms reveal, 225 ms dispersion", () => {
  const { motion: m, feed } = bench();
  feed(299);
  assert.equal(m.opacity, 0);
  feed(1);
  assert.equal(m.status, "Estimated contact");
  feed(60);
  assert.equal(m.reveal, 0.5);
  feed(60);
  assert.equal(m.opacity, 1);
  feed(1, impact);
  assert.equal(m.status, "Motion detected");
  feed(20);
  assert.ok(m.dispersion > 0 && m.dispersion < 1);
  assert.ok(m.opacity > 0 && m.opacity < 1);
  feed(25);
  assert.equal(m.opacity, 0);
  feed(250);
  assert.equal(m.opacity, 0);
  feed(200);
  assert.equal(m.opacity, 1);
});

test("repeated impulses do not restart dispersion or flash contact", () => {
  const { motion: m, feed } = bench();
  feed(500);
  for (let i = 0; i < 7; i++) {
    feed(1, impact);
    if (i) assert.equal(m.opacity, 0);
    feed(254);
    assert.equal(m.status, "Motion detected");
    assert.equal(m.opacity, 0);
  }
  feed(210);
  assert.equal(m.opacity, 1);
});

test("stable tilted gravity produces pitch and roll and prevents false contact", () => {
  const { motion: m, feed } = bench();
  feed(450);
  for (let i = 0; i <= 200; i++) {
    const a = ((i / 200) * Math.PI) / 12;
    feed(1, [
      0.8 * 256 * Math.sin(a),
      -0.6 * 256 * Math.sin(a),
      256 * Math.cos(a),
    ]);
  }
  feed(500, [53, -40, 247]);
  assert.equal(m.status, "Motion detected");
  assert.equal(m.opacity, 0);
  assert.ok(Math.abs(deg(m.orientation) - 15) < 0.15);
  assert.ok(
    Math.abs(m.orientation.x) > 0.03 && Math.abs(m.orientation.z) > 0.03,
  );
  assert.ok(m.position.length() < 1e-8);
  feed(600);
  assert.ok(deg(m.orientation) < 0.01);
  assert.equal(m.opacity, 1);
});

test("recoil remains bounded under extreme inputs and decays at rest", () => {
  const { motion: m, feed } = bench();
  feed(20);
  let peak = 0,
    angle = 0;
  for (let i = 0; i < 1000; i++) {
    const v = i % 2 ? 32767 : -32768;
    feed(1, [v, -v - 1, 256]);
    peak = Math.max(peak, m.position.length());
    angle = Math.max(angle, deg(m.recoil));
  }
  assert.ok(peak > 0.001 && peak <= 0.002000001);
  assert.ok(angle > 0.5 && angle < 1.500001);
  feed(100);
  assert.ok(m.position.length() < 1e-8);
  assert.ok(deg(m.recoil) < 0.001);
});

test("serial gaps, stalled input and source reset cannot verify contact", () => {
  const m = new BoxMotion();
  for (let i = 0; i < 5; i++) {
    const t = i * 640;
    m.push(Array(128).fill(rest), t, true);
    m.advance(t + 635);
    assert.equal(m.opacity, 0);
  }
  m.advance(5000);
  assert.equal(m.status, "Awaiting data");
  assert.equal(m.opacity, 0);
  m.reset();
  m.push([rest, impact], 6000);
  m.advance(6005);
  assert.ok(m.position.length() > 0);
  m.reset();
  assert.equal(m.position.length(), 0);
  assert.equal(m.status, "Awaiting data");
});

test("batch size and render cadence do not change the physics", () => {
  const rows = Array.from({ length: 128 }, (_, i) =>
    i % 3 === 0 ? impact : rest,
  );
  const clip = new BoxMotion(),
    stream = new BoxMotion();
  clip.push(rows, 0, true);
  for (let i = 0; i < 128; i++) {
    if (i % 8 === 0) stream.push(rows.slice(i, i + 8), 5 * i);
    if (i % 3 === 0) stream.advance(5 * i);
    clip.advance(5 * i);
  }
  stream.advance(635);
  assert.deepEqual(clip.position, stream.position);
  assert.deepEqual(clip.recoil, stream.recoil);
  assert.equal(clip.status, stream.status);
});
