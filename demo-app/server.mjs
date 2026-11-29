// Verdict demo app: a signup page whose form length is decided by a Flagsmith experiment.
// One flag (`signup_form_length`), two versions (control = 6 fields, three_field = 3 fields),
// one metric (`signup_completed`). Exposures come from getExperimentFlag; conversions from trackEvent.
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { readFileSync, existsSync } from "node:fs";
import { Flagsmith, DefaultFlag } from "@flagsmith/nodejs";

loadDotEnv();
const PORT = Number(process.env.PORT ?? 3000);
const FEATURE = process.env.FEATURE ?? "signup_form_length";
const EVENT = process.env.CONVERSION_EVENT ?? "signup_completed";
const ENV_KEY = process.env.FLAGSMITH_SERVER_KEY ?? process.env.FLAGSMITH_ENVIRONMENT_KEY;
if (!ENV_KEY) {
  console.error("Set FLAGSMITH_SERVER_KEY (or FLAGSMITH_ENVIRONMENT_KEY) in .env");
  process.exit(1);
}

const flagsmith = new Flagsmith({
  environmentKey: ENV_KEY,
  enableEvents: true,
  requestTimeoutSeconds: 5,
  retries: 2,
  // Never crash the page because Flagsmith is slow or down: fall back to control.
  defaultFlagHandler: () => new DefaultFlag("control", true),
});

/** @type {Record<string, {label:string,name:string,type:string}[]>} */
const FORMS = {
  control: [
    { label: "Full name", name: "name", type: "text" },
    { label: "Work email", name: "email", type: "email" },
    { label: "Password", name: "password", type: "password" },
    { label: "Company", name: "company", type: "text" },
    { label: "Job title", name: "title", type: "text" },
    { label: "Phone", name: "phone", type: "tel" },
  ],
  three_field: [
    { label: "Full name", name: "name", type: "text" },
    { label: "Work email", name: "email", type: "email" },
    { label: "Password", name: "password", type: "password" },
  ],
};

/** Resolve the version for a visitor. Records the exposure only when enrolled. */
async function variantFor(uid) {
  try {
    const flag = await flagsmith.getExperimentFlag(FEATURE, uid);
    const v = String(flag?.value ?? "control");
    return FORMS[v] ? v : "control";
  } catch (err) {
    console.warn(`[flagsmith] evaluation failed, serving control: ${err.message}`);
    return "control";
  }
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", `http://${req.headers.host}`);
  const uid = cookie(req, "uid") ?? url.searchParams.get("uid") ?? randomUUID();
  res.setHeader("Set-Cookie", `uid=${uid}; Path=/; Max-Age=31536000; SameSite=Lax`);

  try {
    if (req.method === "GET" && url.pathname === "/") {
      const variant = await variantFor(uid);
      res.setHeader("X-Variant", variant);
      return send(res, 200, page(variant), "text/html");
    }
    if (req.method === "POST" && url.pathname === "/signup") {
      await readBody(req, 64 * 1024);
      flagsmith.trackEvent(EVENT, { identifier: uid });
      return send(res, 200, done(), "text/html");
    }
    if (url.pathname === "/healthz") return send(res, 200, "ok", "text/plain");
    return send(res, 404, "not found", "text/plain");
  } catch (err) {
    console.error(err);
    return send(res, 500, "internal error", "text/plain");
  }
});

server.listen(PORT, () => console.log(`verdict demo on http://localhost:${PORT} (flag: ${FEATURE})`));

async function shutdown() {
  server.close();
  await flagsmith.close(5000).catch(() => {}); // flush buffered exposures + conversions
  process.exit(0);
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

// ---------------------------------------------------------------------------- helpers

function page(variant) {
  const fields = FORMS[variant]
    .map((f) => `<label class="block"><span class="text-sm text-zinc-400">${f.label}</span>
      <input required name="${f.name}" type="${f.type}" class="mt-1 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-zinc-100 outline-none focus:border-emerald-500"/></label>`)
    .join("");
  return `<!doctype html><html lang="en" class="dark"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/><title>Acme Cloud · Sign up</title>
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="min-h-screen bg-zinc-950 text-zinc-100 grid place-items-center p-6">
<main class="w-full max-w-md rounded-2xl border border-zinc-800 bg-zinc-900/60 p-8 shadow-2xl">
<p class="text-xs uppercase tracking-widest text-emerald-400">Acme Cloud</p>
<h1 class="mt-2 text-2xl font-semibold">Start your free trial</h1>
<p class="mt-1 text-sm text-zinc-400">No credit card. Deploy in 60 seconds.</p>
<form method="post" action="/signup" class="mt-6 space-y-4">${fields}
<button class="w-full rounded-lg bg-emerald-500 py-2.5 font-medium text-zinc-950 hover:bg-emerald-400">Create account</button></form>
<p class="mt-6 text-center text-[11px] text-zinc-600">variant: <code>${variant}</code></p></main></body></html>`;
}

function done() {
  return `<!doctype html><html><head><script src="https://cdn.tailwindcss.com"></script></head>
<body class="min-h-screen bg-zinc-950 text-zinc-100 grid place-items-center"><h1 class="text-2xl">You're in. 🎉</h1></body></html>`;
}

function send(res, code, body, type) {
  res.writeHead(code, { "Content-Type": `${type}; charset=utf-8` });
  res.end(body);
}

function cookie(req, name) {
  const m = (req.headers.cookie ?? "").match(new RegExp(`(?:^|;\\s*)${name}=([^;]+)`));
  return m ? decodeURIComponent(m[1]) : null;
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) { reject(new Error("body too large")); req.destroy(); return; }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

function loadDotEnv() {
  for (const p of [".env", "../.env"]) {
    if (!existsSync(p)) continue;
    for (const line of readFileSync(p, "utf8").split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
      if (m && process.env[m[1]] === undefined) process.env[m[1]] = m[2].replace(/^["']|["']$/g, "");
    }
  }
}
