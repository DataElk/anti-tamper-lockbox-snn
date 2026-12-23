import test from "node:test";
import assert from "node:assert/strict";
import { BoxMotion } from "../frontend/src/motion.ts";
import { defaultMount, enclosureRow, mounts } from "../frontend/src/mount.ts";

const deg = (radians) => (radians * 180) / Math.PI;
const angle = (m) => deg(2 * Math.acos(Math.min(1, Math.abs(m.orientation.w))));
const dot = (a, b) => a.reduce((sum, n, i) => sum + n * b[i], 0);
const cross = ([x, y, z], [u, v, w]) => [
  y * w - z * v,
  z * u - x * w,
  x * v - y * u,
];

test("proper rotations preserve handedness, norm and raw classifier trace", () => {
  const row = Object.freeze([1, 2, 3, 0x22, -64, 42, 11, -1]);
  const cases = [
    [1, 2, 3],
    [-2, 1, 3],
    [2, -1, 3],
    [1, -3, 2],
    [3, 1, 2],
    [-1, 3, 2],
    [-3, -1, 2],
    [1, 3, -2],
  ];
  assert.equal(mounts.length, cases.length);
  for (const [i, mount] of mounts.entries()) {
    const transformed = enclosureRow(row, mount);
    assert.deepEqual(transformed, [...cases[i], ...row.slice(3)]);
    const [x, y, z] = [
      [1, 0, 0],
      [0, 1, 0],
      [0, 0, 1],
    ].map((v) => enclosureRow(v, mount));
    assert.equal(dot(cross(x, y), z), 1);
    assert.equal(Math.hypot(...transformed.slice(0, 3)), Math.hypot(1, 2, 3));
  }
  assert.equal(defaultMount, "+Y Up (90°)");
  assert.deepEqual(enclosureRow([11, 259, -4], defaultMount), [-4, 11, 259]);
  assert.deepEqual(enclosureRow([0, 259, 0], defaultMount), [0, 0, 259]);
  assert.deepEqual(
    enclosureRow([0, 259, -32768], "+Y Up (0°)"),
    [0, 32768, 259],
  );
});

test("production mounting maps rear/front tilt to left/right and keeps level gravity", () => {
  const map = (row) => enclosureRow(row, "+Z Up (90°)");
  assert.deepEqual(map([0, 0, 256]), [0, 0, 256]);
  assert.deepEqual(map([0, 128, 222]), [-128, 0, 222]);
  assert.deepEqual(map([0, -128, 222]), [128, 0, 222]);
});

function bench() {
  const m = new BoxMotion();
  let t = 0;
  function feed(row, n, boundary = false) {
    for (let i = 0; i < n; i++) {
      m.push([enclosureRow(row, defaultMount)], t, boundary && i === 0);
      m.advance(t);
      t += 5;
    }
  }
  return {
    m,
    feed,
    skip(ms) {
      t += ms;
      m.advance(t - 5);
    },
  };
}

test("bench +Y rest is level, conservative across gaps, then recovers", () => {
  const { m, feed } = bench();
  for (let t = 0; t < 500; t++)
    feed([(t % 3) - 1, 259 + (t % 2), -2 + (t % 2)], 1);
  assert.equal(m.status, "Estimated contact");
  assert.equal(m.opacity, 1);
  assert.ok(angle(m) < 0.45);
  feed([0, 259, 0], 10, true);
  assert.equal(m.opacity, 0);
  feed([0, 259, 0], 420);
  assert.equal(m.opacity, 1);
});

test("side pose survives noisy samples and repeated lost batches without snapping", () => {
  const { m, feed, skip } = bench();
  feed([0, 259, 0], 500);
  for (let i = 0; i <= 300; i++) {
    const a = (i * Math.PI) / 600;
    feed([0, Math.round(259 * Math.cos(a)), Math.round(259 * Math.sin(a))], 1);
  }
  feed([0, 0, 259], 450);
  assert.ok(Math.abs(angle(m) - 90) < 0.1);
  const side = m.orientation.clone();
  for (let i = 0; i < 500; i++) {
    if (i % 50 === 0) skip(i === 200 ? 220 : 50);
    feed([(i % 5) - 2, ((i * 3) % 5) - 2, 259], 1, i % 50 === 0);
    assert.ok(deg(m.orientation.angleTo(side)) < 0.4);
    assert.ok(m.position.length() < 1e-8);
  }
  feed([0, 0, 259], 400);
  assert.equal(m.status, "Motion detected");
  assert.equal(m.opacity, 0);
  m.reset();
  assert.equal(angle(m), 0);
});

test("inverted gravity does not choose a random tilt axis on each noisy tick", () => {
  const { m, feed } = bench();
  feed([0, -259, 0], 500);
  const inverted = m.orientation.clone();
  assert.ok(Math.abs(angle(m) - 180) < 0.1);
  for (let i = 0; i < 400; i++) {
    feed([(i % 5) - 2, -259, ((i * 2) % 5) - 2], 1);
    assert.ok(deg(inverted.angleTo(m.orientation)) < 0.4);
  }
});

test("gravity convergence at 30 degrees is continuous across short discontinuities", () => {
  const { m, feed, skip } = bench();
  const row = [129, 224, 0];
  feed(row, 500);
  const pose = m.orientation.clone();
  assert.ok(Math.abs(angle(m) - 30) < 0.2);
  for (let i = 0; i < 12; i++) {
    skip(75);
    feed(row, 40, true);
    assert.ok(deg(pose.angleTo(m.orientation)) < 0.1);
  }
});
