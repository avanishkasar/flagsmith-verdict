// Traffic simulator: drives real HTTP visits through the running demo app, so every exposure and
// conversion reaches Flagsmith through the same SDK code path a real browser would use.
// Behaviour model (documented, so results are explainable): every form field a visitor must fill
// keeps them with probability KEEP_PER_FIELD; a visitor who gets past the fields signs up with
// probability INTENT. 6 fields -> ~14.8%, 3 fields -> ~20.0% expected conversion.
//
//   node simulate.mjs --visitors 2000 --concurrency 16 --base http://localhost:3000
import { randomUUID } from "node:crypto";

const arg = (k, d) => {
  const i = process.argv.indexOf(`--${k}`);
  return i > -1 ? process.argv[i + 1] : d;
};
const BASE = arg("base", "http://localhost:3000");
const VISITORS = Number(arg("visitors", 2000));
const CONCURRENCY = Number(arg("concurrency", 16));
const INTENT = Number(arg("intent", 0.27));
const KEEP_PER_FIELD = Number(arg("keep", 0.905));
const FIELDS = { control: 6, three_field: 3 };

const stats = {};
let done = 0;
let errors = 0;
let issued = 0; // claimed synchronously, so workers never overshoot VISITORS

async function visit() {
  const uid = `sim-${randomUUID()}`;
  const headers = { Cookie: `uid=${uid}` };
  const r = await fetch(`${BASE}/`, { headers, signal: AbortSignal.timeout(10_000) });
  if (!r.ok) throw new Error(`GET / -> ${r.status}`);
  await r.arrayBuffer();
  const variant = r.headers.get("x-variant") ?? "three_field"; // flag removed: everyone gets 3 fields
  const s = (stats[variant] ??= { visits: 0, signups: 0 });
  s.visits++;
  const p = INTENT * KEEP_PER_FIELD ** (FIELDS[variant] ?? 6);
  if (Math.random() < p) {
    await new Promise((res) => setTimeout(res, 50 + Math.random() * 200)); // "typing"
    const post = await fetch(`${BASE}/signup`, {
      method: "POST", headers: { ...headers, "Content-Type": "application/x-www-form-urlencoded" },
      body: "name=a&email=a%40b.co&password=x", signal: AbortSignal.timeout(10_000),
    });
    if (!post.ok) throw new Error(`POST /signup -> ${post.status}`);
    s.signups++;
  }
}

async function worker() {
  while (issued < VISITORS) {
    issued++;
    try { await visit(); done++; } catch (e) { errors++; if (errors < 5) console.warn(e.message); }
    if ((done + errors) % 100 === 0) process.stdout.write(`\r${done + errors}/${VISITORS}`);
  }
}

await Promise.all(Array.from({ length: CONCURRENCY }, worker));
const summary = Object.fromEntries(Object.entries(stats).map(([k, v]) =>
  [k, { ...v, rate: +(v.signups / v.visits).toFixed(4) }]));
console.log(`\n${JSON.stringify({ visitors: done, errors, observed: summary })}`);
