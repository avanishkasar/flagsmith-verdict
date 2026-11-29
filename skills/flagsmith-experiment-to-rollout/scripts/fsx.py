#!/usr/bin/env python3
"""fsx: the token-frugal, safety-gated driver behind the flagsmith-experiment-to-rollout skill.

Every Flagsmith call goes through the official `flagsmith` CLI (never raw HTTP), so the skill
inherits the CLI's auth (OAuth, static keys, CI OIDC) and self-hosted routing for free.
Every command prints exactly ONE line of compact JSON so an agent spends almost no tokens
reading it. Every write is preceded by a snapshot and appended to an audit ledger.

Stdlib only. Python 3.9+.

Commands
  preflight                       CLI/auth/context/prod check
  create   --plan PLAN.json       flag + variants + metric + experiment (idempotent)
  start    --confirm ID           start the experiment (locks the flag, enables rollout)
  status   [--refresh]            exposures, lift, chance-to-win, SRM, and a verdict
  ship     --decision D --confirm ID [--variant KEY]   complete experiment, serve the winner
  kill     --confirm FEATURE      emergency: disable the flag now
  rollback --confirm FEATURE      restore the flag to its pre-experiment snapshot
  cleanup                         after ship: code references to delete, grouped by file
  report                          markdown PR body: evidence, audit trail, undo
  tokens   FILE...                estimate tokens of captured agent-visible output
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, Optional

STATE_DIR = Path(os.environ.get("FSX_STATE_DIR", ".verdict"))
STATE_FILE = STATE_DIR / "state.json"
LEDGER_FILE = STATE_DIR / "ledger.jsonl"
SNAP_DIR = STATE_DIR / "snapshots"
CLI = os.environ.get("FLAGSMITH_BIN", "flagsmith")
CLI_TIMEOUT_S = float(os.environ.get("FSX_CLI_TIMEOUT", "45"))
PROD_PATTERN = re.compile(r"\b(prod|production|live|prd)\b", re.IGNORECASE)

# Decision thresholds (override with env vars; documented in references/decision-rules.md)
P_WIN = float(os.environ.get("FSX_P_WIN", "0.95"))
MIN_N = int(os.environ.get("FSX_MIN_N", "100"))
SRM_ALPHA = float(os.environ.get("FSX_SRM_ALPHA", "0.01"))
CONTROL = "control"


# ----------------------------------------------------------------------------- output


def emit(obj: dict[str, Any], code: int = 0) -> NoReturn:
    """One compact JSON line, then exit. This is the only thing the agent reads."""
    sys.stdout.write(json.dumps(obj, separators=(",", ":"), default=str) + "\n")
    sys.stdout.flush()
    sys.exit(code)


def fail(msg: str, code: int = 1, **extra: Any) -> NoReturn:
    emit({"ok": False, "error": msg, **extra}, code)


# ----------------------------------------------------------------------------- CLI transport


class CliError(RuntimeError):
    def __init__(self, args: list[str], code: int, stderr: str) -> None:
        self.code = code
        self.stderr = stderr.strip()
        super().__init__(f"flagsmith {' '.join(args)} -> exit {code}: {self.stderr[:300]}")


def cli(args: list[str], *, stdin: Optional[str] = None, parse: bool = True,
        retries: int = 2) -> Any:
    """Run the Flagsmith CLI with --json. Retries transient failures with backoff."""
    if shutil.which(CLI) is None:
        fail("flagsmith CLI not found", hint="curl -fsSL https://get.flagsmith.com | sh")
    full = [CLI, *args, "--json", "--no-input"]
    last: Optional[CliError] = None
    for attempt in range(retries + 1):
        try:
            proc = subprocess.run(full, input=stdin, capture_output=True, text=True,
                                  timeout=CLI_TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired:
            last = CliError(args, 124, f"timed out after {CLI_TIMEOUT_S}s")
        else:
            if proc.returncode == 0:
                out = proc.stdout.strip()
                if not parse:
                    return out
                return json.loads(out) if out else None
            last = CliError(args, proc.returncode, proc.stderr or proc.stdout)
            transient = any(s in last.stderr for s in ("502", "503", "504", "timeout",
                                                         "connection reset", "EOF"))
            if not transient:
                break
        time.sleep(1.5 * (2 ** attempt))
    assert last is not None
    raise last


def api(method: str, path: str, body: Optional[dict[str, Any]] = None) -> Any:
    args = ["api", path, "-X", method]
    if body is not None:
        args += ["--input", "-"]
    return cli(args, stdin=json.dumps(body) if body is not None else None)


# ----------------------------------------------------------------------------- state + audit


@dataclass
class State:
    env_key: str = ""
    env_name: str = ""
    project: str = ""
    feature: str = ""
    feature_id: int = 0
    metric_id: int = 0
    experiment_id: int = 0
    event: str = ""
    variants: dict[str, int] = field(default_factory=dict)  # key -> multivariate option id
    last_verdict: dict[str, Any] = field(default_factory=dict)  # last `fsx status` result

    @classmethod
    def load(cls) -> "State":
        if not STATE_FILE.exists():
            return cls()
        raw = json.loads(STATE_FILE.read_text("utf-8"))
        known = {f for f in cls.__dataclass_fields__}  # tolerate older/newer state files
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.__dict__, indent=2), "utf-8")
        tmp.replace(STATE_FILE)  # atomic on POSIX and Windows


def ledger(action: str, **data: Any) -> None:
    """Append-only audit trail: who changed what, when, and how to undo it."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "action": action,
           "actor": os.environ.get("FSX_ACTOR") or os.environ.get("USER")
           or os.environ.get("USERNAME") or "agent", **data}
    with LEDGER_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")


def snapshot(feature: str) -> Path:
    """Capture the flag's current state before any write. Rollback restores from this."""
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    data = cli(["flag", "get", feature])
    path = SNAP_DIR / f"{feature}-{time.time_ns() // 1_000_000}.json"
    path.write_text(json.dumps(data, indent=2), "utf-8")
    return path


def latest_snapshot(feature: str) -> Optional[Path]:
    snaps = sorted(SNAP_DIR.glob(f"{feature}-*.json"))
    return snaps[0] if snaps else None  # the FIRST snapshot is the pre-experiment state


# ----------------------------------------------------------------------------- safety


def context() -> dict[str, Any]:
    cfg = cli(["config"]) or {}
    flat = json.dumps(cfg)
    env_key = os.environ.get("FLAGSMITH_ENVIRONMENT") or _find(cfg, "environment") or ""
    return {"cfg": cfg, "env_key": str(env_key), "raw": flat}


def _find(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key and isinstance(v, (str, int)):
                return v
            if k == key and isinstance(v, dict) and "value" in v:
                return v["value"]
            found = _find(v, key)
            if found is not None:
                return found
    if isinstance(obj, list):
        for v in obj:
            found = _find(v, key)
            if found is not None:
                return found
    return None


def env_name(env_key: str) -> str:
    try:
        env = cli(["environment", "get", env_key])
        return str(_find(env, "name") or "")
    except CliError:
        return ""


def require_confirm(given: str, expected: Any, what: str) -> None:
    """Human-in-the-loop gate: the agent must pass back the exact id the human approved."""
    if str(given) != str(expected):
        fail(f"approval mismatch for {what}", need=str(expected), got=given,
             hint="Show the human the plan, get an explicit yes, then pass --confirm <id>.")


def prod_gate(name: str, allow: bool) -> None:
    if PROD_PATTERN.search(name or "") and not allow:
        fail("production environment: refused without --allow-prod",
             env=name, hint="Ask the human to confirm this is intended for production.")


# ----------------------------------------------------------------------------- statistics


def srm_chi2_p(observed: list[int], shares: list[float]) -> Optional[float]:
    """Sample-ratio-mismatch p-value (chi-square goodness of fit). Local fallback when
    Flagsmith has not computed one yet; uses the Wilson-Hilferty normal approximation."""
    total = sum(observed)
    if total < 50 or len(observed) < 2 or sum(shares) <= 0:
        return None
    norm = [s / sum(shares) for s in shares]
    chi2 = sum((o - total * s) ** 2 / (total * s) for o, s in zip(observed, norm) if s > 0)
    k = len(observed) - 1
    z = ((chi2 / k) ** (1 / 3) - (1 - 2 / (9 * k))) / math.sqrt(2 / (9 * k))
    return 0.5 * math.erfc(z / math.sqrt(2))


def verdict(payload: dict[str, Any], metric_id: int, shares: dict[str, float]
            ) -> dict[str, Any]:
    """Turn Flagsmith's Bayesian results payload into a single, auditable decision."""
    metrics = payload.get("metrics") or []
    m = next((x for x in metrics if x.get("metric_id") == metric_id), metrics[0] if metrics else None)
    if m is None:
        return {"verdict": "WAIT", "why": "no metric results yet"}
    variants: dict[str, dict[str, float]] = m.get("variants") or {}
    inference: dict[str, Optional[dict[str, float]]] = m.get("inference") or {}
    n = {k: int(v.get("n", 0)) for k, v in variants.items()}
    rate = {k: round(v["sum"] / v["n"], 4) for k, v in variants.items() if v.get("n")}

    srm = payload.get("srm_p_value")
    if srm is None and shares:
        srm = srm_chi2_p([n.get(k, 0) for k in shares], list(shares.values()))
    out: dict[str, Any] = {"n": n, "rate": rate,
                           "srm_p": None if srm is None else round(srm, 4)}

    if srm is not None and srm < SRM_ALPHA:
        return {**out, "verdict": "STOP_SRM",
                "why": f"traffic split differs from plan (p={srm:.4f}); bucketing or "
                       "exposure logging is broken, results are not trustworthy"}
    small = [k for k, c in n.items() if c < MIN_N]
    if small or CONTROL not in n:
        return {**out, "verdict": "KEEP_RUNNING",
                "why": f"need >= {MIN_N} exposed per arm", "short": small}

    scored = {k: v for k, v in inference.items() if v and k != CONTROL}
    if not scored:
        return {**out, "verdict": "KEEP_RUNNING", "why": "no inference yet"}
    best_key, best = max(scored.items(), key=lambda kv: kv[1]["chance_to_win"])
    out["leader"] = best_key
    out["p_win"] = round(best["chance_to_win"], 4)
    out["lift"] = (f"{best['lift']*100:+.1f}% "
                   f"[{best['ci_low']*100:+.1f},{best['ci_high']*100:+.1f}]")

    if best["chance_to_win"] >= P_WIN and best["ci_low"] > 0:
        return {**out, "verdict": "SHIP_VARIANT", "ship": best_key}
    if all(v["chance_to_win"] <= 1 - P_WIN and v["ci_high"] < 0 for v in scored.values()):
        return {**out, "verdict": "SHIP_CONTROL", "ship": CONTROL,
                "why": "every variant is credibly worse than control"}
    return {**out, "verdict": "KEEP_RUNNING",
            "why": f"best chance-to-win {best['chance_to_win']:.2f} < {P_WIN}"}


# ----------------------------------------------------------------------------- commands


def cmd_preflight(_: argparse.Namespace) -> None:
    if shutil.which(CLI) is None:
        fail("flagsmith CLI not found", hint="curl -fsSL https://get.flagsmith.com | sh")
    ver = subprocess.run([CLI, "--version"], capture_output=True, text=True).stdout.strip()
    major = re.search(r"(\d+)\.", ver)
    if not major or int(major.group(1)) < 2:
        fail("flagsmith CLI v2+ required", found=ver)
    ctx = context()
    if not ctx["env_key"]:
        fail("no environment bound", hint="flagsmith init --project <p> --environment <key>")
    name = env_name(ctx["env_key"])
    try:
        wh = api("GET", f"api/v1/environments/{ctx['env_key']}/warehouse-connections/")
        rows = wh.get("results", wh) if isinstance(wh, dict) else wh
        warehouse = (rows[0].get("warehouse_type") if rows else "managed")
    except CliError as e:
        warehouse = f"unknown({e.code})"
    st = State.load()
    st.env_key, st.env_name = ctx["env_key"], name
    st.save()
    emit({"ok": True, "cli": ver.split()[-1], "env": name, "env_key": ctx["env_key"],
          "prod": bool(PROD_PATTERN.search(name)), "warehouse": warehouse})


def cmd_create(a: argparse.Namespace) -> None:
    plan = json.loads(Path(a.plan).read_text("utf-8"))
    for key in ("feature", "hypothesis", "event", "variants"):
        if key not in plan:
            fail(f"plan missing '{key}'")
    variants: list[dict[str, Any]] = plan["variants"]
    if any(not v.get("key") or v["key"] == CONTROL for v in variants):
        fail("every variant needs a unique key that is not 'control' (keyless variants record no exposures)")
    if sum(float(v["weight"]) for v in variants) >= 100:
        fail("variant weights must leave a share for control")

    st = State.load()
    if not st.env_key:
        fail("run preflight first")
    prod_gate(st.env_name, a.allow_prod)
    env = st.env_key
    feature = plan["feature"]

    # 1. flag (idempotent): create if missing, add any missing variants at weight 0
    existing = {f.get("name"): f for f in (cli(["feature", "list"]) or []) if isinstance(f, dict)}
    created_flag = feature not in existing
    if created_flag:
        cli(["feature", "create", feature, "--value", CONTROL, "--enabled",
             "--description", plan["hypothesis"][:200]])
    detail = cli(["feature", "get", feature])
    have = {o.get("key"): o.get("id") for o in _variants(detail)}
    for v in variants:
        if v["key"] not in have:
            cli(["feature", "variant", "add", feature, "--value", str(v.get("value", v["key"])),
                 "--key", v["key"], "--weight", "0"])
    detail = cli(["feature", "get", feature])
    opts = {o.get("key"): int(o["id"]) for o in _variants(detail)}
    st.feature, st.feature_id = feature, int(_find(detail, "id") or 0)
    st.variants = {v["key"]: opts[v["key"]] for v in variants}
    snap = snapshot(feature)

    # 2. metric (reuse by event name)
    metrics = api("GET", f"api/v1/environments/{env}/experiment-metrics/")
    mrows = metrics.get("results", metrics) if isinstance(metrics, dict) else metrics
    metric = next((m for m in mrows if (m.get("definition") or {}).get("event") == plan["event"]), None)
    if metric is None:
        metric = api("POST", f"api/v1/environments/{env}/experiment-metrics/", {
            "name": plan.get("metric_name", plan["event"]), "aggregation": "occurrence",
            "direction": plan.get("direction", "up"),
            "definition": {"version": 1, "event": plan["event"]}})
    st.metric_id, st.event = int(metric["id"]), plan["event"]

    # 3. experiment (not started: starting locks the flag; that needs human approval)
    exps = api("GET", f"api/v1/environments/{env}/experiments/?q={feature}")
    erows = exps.get("results", exps) if isinstance(exps, dict) else exps
    def _fid(e: dict[str, Any]) -> Any:
        f = e.get("feature")
        return f.get("id") if isinstance(f, dict) else f

    exp = next((e for e in erows
                if e.get("status") != "completed" and _fid(e) == st.feature_id), None)
    if exp is None:
        exp = api("POST", f"api/v1/environments/{env}/experiments/", {
            "feature": st.feature_id, "name": plan.get("name", feature),
            "hypothesis": plan["hypothesis"],
            "metrics": [{"metric": st.metric_id, "expected_direction":
                         "decrease" if plan.get("direction") == "down" else "increase"}],
            "experiment_rollout": {
                "enabled": True, "rollout_percentage": float(plan.get("traffic", 100)),
                "feature_state_value": {"type": "string", "value": CONTROL},
                "multivariate_feature_state_values": [
                    {"multivariate_feature_option": st.variants[v["key"]],
                     "percentage_allocation": float(v["weight"])} for v in variants]}})
    st.experiment_id = int(exp["id"])
    st.save()
    ledger("create", feature=feature, experiment=st.experiment_id, metric=st.metric_id,
           snapshot=str(snap), new_flag=created_flag)
    emit({"ok": True, "feature": feature, "experiment_id": st.experiment_id,
          "metric_id": st.metric_id, "variants": st.variants, "status": exp.get("status"),
          "next": f"get human approval, then: fsx start --confirm {st.experiment_id}"})


def _variants(detail: Any) -> list[dict[str, Any]]:
    """`flagsmith feature get --json` names them `variants`; the raw API says `multivariate_options`."""
    return _find_list(detail, "variants") or _find_list(detail, "multivariate_options") or []


def _find_list(obj: Any, key: str) -> Optional[list[Any]]:
    if isinstance(obj, dict):
        if isinstance(obj.get(key), list):
            return obj[key]
        for v in obj.values():
            r = _find_list(v, key)
            if r is not None:
                return r
    return None


def cmd_start(a: argparse.Namespace) -> None:
    st = State.load()
    require_confirm(a.confirm, st.experiment_id, "start")
    prod_gate(st.env_name, a.allow_prod)
    snap = snapshot(st.feature)
    res = api("POST", f"api/v1/environments/{st.env_key}/experiments/{st.experiment_id}/start/", {})
    ledger("start", experiment=st.experiment_id, snapshot=str(snap))
    emit({"ok": True, "status": res.get("status"), "experiment_id": st.experiment_id,
          "dashboard": dashboard(st)})


def dashboard(st: State) -> str:
    base = os.environ.get("FLAGSMITH_DASHBOARD_URL", "https://app.flagsmith.com")
    proj = os.environ.get("FLAGSMITH_PROJECT_ID", "<project>")
    return f"{base}/project/{proj}/environment/{st.env_key}/experiments/{st.experiment_id}"


def _shares(st: State) -> dict[str, float]:
    exp = api("GET", f"api/v1/environments/{st.env_key}/experiments/{st.experiment_id}/")
    mv = _find_list(exp, "multivariate_feature_state_values") or []
    by_id = {v: k for k, v in st.variants.items()}
    shares = {by_id[m["multivariate_feature_option"]]: float(m["percentage_allocation"])
              for m in mv if m.get("multivariate_feature_option") in by_id}
    if shares:
        shares[CONTROL] = max(0.0, 100.0 - sum(shares.values()))
    return shares


def cmd_status(a: argparse.Namespace) -> None:
    st = State.load()
    base = f"api/v1/environments/{st.env_key}/experiments/{st.experiment_id}"
    refreshed: Any = False
    if a.refresh:
        try:
            api("POST", f"{base}/results/refresh/", {})
            refreshed = True
            time.sleep(a.wait)
        except CliError as e:
            refreshed = "throttled" if ("429" in e.stderr or "recently" in e.stderr) else f"err:{e.code}"
    res = (api("GET", f"{base}/results/") or {}).get("results")
    if not res or not res.get("payload"):
        emit({"ok": True, "verdict": "WAIT", "why": "results not computed yet",
              "refreshed": refreshed})
    v = verdict(res["payload"], st.metric_id, _shares(st))
    st.last_verdict = {"as_of": res.get("as_of"), **v}
    st.save()
    emit({"ok": True, "as_of": res.get("as_of"), "refreshed": refreshed, **v})


DECISIONS = ("variant", "control", "disable")


def _decision_from_verdict(v: dict[str, Any]) -> Optional[str]:
    """What the decision rule allows: the winning variant key, or 'control'."""
    if v.get("verdict") == "SHIP_VARIANT":
        return str(v.get("ship"))
    if v.get("verdict") == "SHIP_CONTROL":
        return CONTROL
    return None


def cmd_ship(a: argparse.Namespace) -> None:
    st = State.load()
    require_confirm(a.confirm, st.experiment_id, "ship")
    prod_gate(st.env_name, a.allow_prod)
    expected = _decision_from_verdict(st.last_verdict)
    asked = a.variant if a.decision == "variant" else a.decision
    if expected is None or expected != asked:
        if not a.override:
            fail("ship does not match the latest verdict", verdict=st.last_verdict.get("verdict"),
                 allowed=expected, asked=asked,
                 hint="run `fsx status --refresh`; only ship SHIP_* verdicts, or pass "
                      "--override \"<reason the human gave>\" (logged to the ledger)")
    body: dict[str, Any] = {"rollout_decision": a.decision}
    if a.decision == "variant":
        if a.variant not in st.variants:
            fail("unknown variant", known=list(st.variants))
        body["rollout_variant"] = st.variants[a.variant]
    snap = snapshot(st.feature)
    res = api("POST", f"api/v1/environments/{st.env_key}/experiments/{st.experiment_id}/complete/", body)
    ledger("ship", experiment=st.experiment_id, decision=a.decision, variant=a.variant,
           verdict=st.last_verdict, override=a.override or None,
           snapshot=str(snap), rollback=f"fsx rollback --confirm {st.feature}")
    emit({"ok": True, "status": res.get("status"), "serving": a.variant or a.decision,
          "rollback": f"fsx rollback --confirm {st.feature}"})


def cmd_kill(a: argparse.Namespace) -> None:
    st = State.load()
    require_confirm(a.confirm, st.feature, "kill")
    snap = snapshot(st.feature)
    cli(["flag", "disable", st.feature, "--yes"])  # fsx's own --confirm gate already passed
    ledger("kill", feature=st.feature, snapshot=str(snap), reason=a.reason)
    emit({"ok": True, "feature": st.feature, "enabled": False,
          "undo": f"fsx rollback --confirm {st.feature}"})


def cmd_rollback(a: argparse.Namespace) -> None:
    st = State.load()
    require_confirm(a.confirm, st.feature, "rollback")
    snap = latest_snapshot(st.feature)
    if snap is None:
        fail("no snapshot to roll back to")
    data = json.loads(snap.read_text("utf-8"))
    enabled = bool(_find(data, "enabled"))
    value = _find(data, "value")
    if value is None:
        value = _find(data, "feature_state_value")
    args = ["flag", "update", st.feature, "--enable" if enabled else "--disable", "--yes"]
    if value is not None:
        args += ["--value", str(value)]
    for v in _variants(data):  # restore the variant split exactly as it was
        key = v.get("key") or v.get("id")
        weight = v.get("weight", v.get("percentage_allocation", 0))
        args += ["--weight", f"{key}={weight}"]
    cli(args)
    ledger("rollback", feature=st.feature, restored_from=str(snap))
    emit({"ok": True, "feature": st.feature, "restored_from": snap.name, "enabled": enabled})


def cmd_cleanup(_: argparse.Namespace) -> None:
    """After shipping: every code reference the agent must edit, grouped by file."""
    st = State.load()
    if not st.feature:
        fail("no experiment in state")
    shipped = next((json.loads(l) for l in reversed(_ledger_lines()) if '"action":"ship"' in l), None)
    if shipped is None:
        fail("nothing shipped yet; cleanup runs after `fsx ship`")
    proc = subprocess.run(["git", "grep", "-n", "-I", "-e", st.feature, "--", ".",
                           ":(exclude).verdict", ":(exclude)*.md", ":(exclude)*.json"],
                          capture_output=True, text=True, check=False)
    refs: dict[str, list[int]] = {}
    test_refs: dict[str, list[int]] = {}
    test_path = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_|[._-](test|spec)\.")
    for line in proc.stdout.splitlines():
        path, _, rest = line.partition(":")
        num = rest.split(":", 1)[0]
        if num.isdigit():
            (test_refs if test_path.search(path) else refs).setdefault(path, []).append(int(num))
    keep = shipped.get("variant") or shipped.get("decision")
    losers = [k for k in [CONTROL, *st.variants] if k != keep]
    emit({"ok": True, "feature": st.feature, "keep": keep, "delete_branches": losers,
          "refs": refs, "test_refs": test_refs, "also": [f"trackEvent('{st.event}') stays only if another test uses it"],
          "next": "edit refs, git commit, then: fsx report > pr.md && gh pr create -F pr.md"})


def _ledger_lines() -> list[str]:
    return LEDGER_FILE.read_text("utf-8").splitlines() if LEDGER_FILE.exists() else []


def cmd_report(_: argparse.Namespace) -> None:
    """Markdown PR body: decision, evidence, audit trail, undo. Printed raw, not JSON."""
    st = State.load()
    v = st.last_verdict
    def pct(x: Any) -> str:
        return f"{x * 100:.1f}%" if isinstance(x, (int, float)) else "-"

    def prob(x: Any) -> str:
        return f"{x * 100:.2f}%" if isinstance(x, (int, float)) else "-"

    rows = "\n".join(f"| `{k}` | {v.get('n', {}).get(k, '-')} | {pct(v.get('rate', {}).get(k))} |"
                     for k in [CONTROL, *st.variants])
    trail = "\n".join(_ledger_lines()[-8:])
    sys.stdout.write(f"""## Ship `{v.get('ship', '?')}` for `{st.feature}`

Experiment #{st.experiment_id} ran on Flagsmith, and the decision rule returned **{v.get('verdict', '?')}**.

| Version | Exposed | Conversion |
|---|---|---|
{rows}

- Chance to win: **{prob(v.get('p_win'))}** · Lift (95% CI): **{v.get('lift', '-')}** · SRM p: {v.get('srm_p', '-')}
- Results as of {v.get('as_of', '-')}

This PR removes the losing code path and the flag check. Archive the flag after this is deployed:
`flagsmith feature update {st.feature} --archive`

**Undo:** `fsx rollback --confirm {st.feature}`

<details><summary>Audit ledger</summary>

```jsonl
{trail}
```
</details>
""")
    sys.exit(0)


def cmd_tokens(a: argparse.Namespace) -> None:
    """~4 chars/token heuristic over every captured line the agent read."""
    total_chars = sum(len(Path(f).read_text("utf-8", errors="replace")) for f in a.files)
    emit({"ok": True, "files": len(a.files), "chars": total_chars,
          "est_tokens": math.ceil(total_chars / 4)})


def main() -> None:
    p = argparse.ArgumentParser(prog="fsx", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight").set_defaults(fn=cmd_preflight)
    c = sub.add_parser("create"); c.add_argument("--plan", required=True)
    c.add_argument("--allow-prod", action="store_true"); c.set_defaults(fn=cmd_create)
    s = sub.add_parser("start"); s.add_argument("--confirm", required=True)
    s.add_argument("--allow-prod", action="store_true"); s.set_defaults(fn=cmd_start)
    t = sub.add_parser("status"); t.add_argument("--refresh", action="store_true")
    t.add_argument("--wait", type=float, default=20.0); t.set_defaults(fn=cmd_status)
    h = sub.add_parser("ship"); h.add_argument("--decision", choices=DECISIONS, required=True)
    h.add_argument("--variant"); h.add_argument("--confirm", required=True)
    h.add_argument("--allow-prod", action="store_true")
    h.add_argument("--override", default="", help="ship against the verdict; reason is logged")
    h.set_defaults(fn=cmd_ship)
    sub.add_parser("cleanup").set_defaults(fn=cmd_cleanup)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    k = sub.add_parser("kill"); k.add_argument("--confirm", required=True)
    k.add_argument("--reason", default=""); k.set_defaults(fn=cmd_kill)
    r = sub.add_parser("rollback"); r.add_argument("--confirm", required=True)
    r.set_defaults(fn=cmd_rollback)
    tk = sub.add_parser("tokens"); tk.add_argument("files", nargs="+"); tk.set_defaults(fn=cmd_tokens)
    args = p.parse_args()
    try:
        args.fn(args)
    except CliError as e:
        fail(str(e), code=2)
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        fail(f"{type(e).__name__}: {e}", code=3)


if __name__ == "__main__":
    main()
