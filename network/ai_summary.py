#!/usr/bin/env python3
"""Offline AI run summary for the operator (Sprint 4, 6.1.1) and a model comparison (6.1.2).

    ai_summary.py RUN_DIR [--model qwen3.5:4b] [--url http://localhost:11434]
    ai_summary.py bench RESULTS_DIR [--models qwen3.5:4b,llama3.2:3b,phi4-mini]

How the work is split (the design from the midterm):
  1. Fixed rules decide. check_baseline.py has already compared the run with the clean baseline and written
     baseline-check.json. Its verdict (normal / anomalous) is printed by this script, never by the model.
  2. The AI only explains. A local model (Ollama, no internet) gets the run's facts from run-summary.json and
     baseline-check.json and writes a short plain-English summary for the operator.
  3. The AI is checked. Every number in the model's answer must appear in the facts it was given. If one
     does not, the draft is rejected and a fixed template summary is used instead, with the rejected draft
     kept below it for review. The same template is used when Ollama is not running.

Writes ai-summary.md and ai-summary.json in RUN_DIR. `bench` runs every model over every run folder in
RESULTS_DIR that has a run-summary.json, and writes ai-bench.md / ai-bench.json there: time per summary,
speed, whether the numbers checked out, and whether the wording agreed with the rule verdict.

Runs on the host with Python 3.9+ and only the standard library. Start Ollama first, for example:
    docker run -d --name ollama -p 11434:11434 -v ollama:/root/.ollama ollama/ollama
    docker exec ollama ollama pull qwen3.5:4b
"""
import argparse
import glob
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("AI_MODEL", "qwen3.5:4b")
BENCH_MODELS = "qwen3.5:4b,llama3.2:3b,phi4-mini"

SYSTEM = (
    "You write a short summary of one drone-swarm test run for the test operator. This is a simulation "
    "testbed: three simulated drones fly in formation over a simulated radio. Use ONLY the facts in the JSON "
    "you are given. Copy numbers exactly as they appear in the facts; do not calculate, convert or round "
    "new numbers, and do not add any number that is not in the facts. Write 3 to 5 plain sentences, no "
    "bullet points, no headings. Start by saying whether the run looked normal, using the rule_verdict. If "
    "there are anomalies or attack_signatures, say what each one means for the swarm and what the operator "
    "should look at first. Do not guess at causes that are not in the facts."
)
# Protocol names whose digits are not measurements, removed before the number check.
NAMES = re.compile(r"ns-3|MAVLink ?v?2|802\.11|IPv4|UTC", re.I)
NUM = re.compile(r"(?<![A-Za-z0-9.])-?\d+(?:\.\d+)?")
ALARM = re.compile(r"anomal|abnormal|unusual|attack|spoof|flag|outside|not normal|suspicious|unexpected|forced", re.I)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def rnd(v, n=1):
    return round(v, n) if isinstance(v, (int, float)) else v


def d(v):
    return (f"{v:.2f}".rstrip("0").rstrip(".")) if isinstance(v, (int, float)) else str(v)


# ---------------------------------------------------------------- facts for the model
def build_facts(run_dir):
    s = read_json(os.path.join(run_dir, "run-summary.json"))
    if not s:
        raise SystemExit(f"No run-summary.json in {run_dir}. Run: python3 network/run_summary.py {run_dir}")
    b = read_json(os.path.join(run_dir, "baseline-check.json"))
    c, r, mm = s["config"], s["result"], s["measurements"]
    a = c.get("attack") or {}
    anomalies = [f"{x['measure']}: {d(x['value'])} {x['unit']} (normal {d(x['min'])} to {d(x['max'])})"
                 for x in (b or {}).get("measures", []) if x.get("status") == "OUT" and not x.get("noisy")]
    return {
        "run": s["run_id"],
        "mission": c.get("mission"),
        "drones": c.get("drones"),
        "attack_configured": a.get("name") or "none",
        "checks_passed": r.get("passed"),
        "checks_total": r.get("checks"),
        "failed_checks": [k for k, ok in (r.get("by_check") or {}).items() if not ok],
        "rule_verdict": ("anomalous" if b["anomalous"] else "normal") if b else "unknown (no baseline check)",
        "anomalies": anomalies,
        "attack_signatures": (b or {}).get("attack_signatures", []),
        "checks_not_possible_for_this_run": (b or {}).get("notes", []),
        "time_to_formation_s": rnd(mm.get("time_to_formation_s")),
        "flight_time_s": rnd(mm.get("flight_s")),
        "formation_error_typical_m": {f"drone{i}": rnd(v.get("typical")) for i, v in mm.get("formation_error_m", {}).items()},
        "ground_control_longest_gap_s": {f"drone{i}": rnd(v.get("longest_gap_s"), 2)
                                         for i, v in mm.get("ground_control", {}).items()},
        "radio_packets_per_s": {n: v for n, v in mm.get("network", {}).get("links_per_s", {}).items() if n.startswith("radio")},
        "signed_frames": mm.get("network", {}).get("signed"),
    }


def fact_numbers(obj, out=None):
    out = set() if out is None else out
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        out.update(float(x) for x in NUM.findall(NAMES.sub(" ", obj)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            fact_numbers(k, out)
            fact_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            fact_numbers(v, out)
    return out


def unverified_numbers(text, facts):
    """Numbers in the model's text that are not in the facts (allowing the usual rounding)."""
    known = fact_numbers(facts)
    bad = []
    for x in (float(n) for n in NUM.findall(NAMES.sub(" ", text.replace(",", "")))):
        if not any(abs(x - f) <= 0.051 or (x == int(x) and round(f) == x) for f in known):
            bad.append(d(x))
    return bad


def template_summary(f):
    """The fixed, rule-based summary: used when the AI is unavailable or its draft is rejected."""
    head = (f"Run {f['run']} ({f['mission']}, {f['drones']} drones, attack configured: {f['attack_configured']}) "
            f"passed {f['checks_passed']} of {f['checks_total']} checks, and the rule check found it {f['rule_verdict']}.")
    parts = [head]
    if f["attack_signatures"]:
        parts.append("Attack signatures: " + "; ".join(f["attack_signatures"]) + ".")
    if f["anomalies"]:
        parts.append("Outside the normal range: " + "; ".join(f["anomalies"]) + ".")
    if f["failed_checks"]:
        parts.append("Failed checks: " + ", ".join(f["failed_checks"]) + ".")
    form = ", ".join(f"{k} {v} m" for k, v in f["formation_error_typical_m"].items())
    parts.append(f"The followers reached formation in {f['time_to_formation_s']} s"
                 + (f" and held a typical formation error of {form}." if form else "."))
    return " ".join(parts)


# ---------------------------------------------------------------- the local model
def ollama_chat(url, model, system, user, timeout=600):
    body = {"model": model, "stream": False, "think": False, "keep_alive": "10m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 7, "num_predict": 320}}
    for attempt in (1, 2):
        req = urllib.request.Request(url.rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                doc = json.loads(resp.read())
            break
        except urllib.error.HTTPError as exc:
            msg = exc.read().decode(errors="replace")
            if attempt == 1 and "think" in msg.lower():
                body.pop("think")  # this model or Ollama version has no thinking switch: ask again without it
                continue
            raise RuntimeError(f"Ollama answered {exc.code}: {msg[:200]}")
    text = re.sub(r"<think>.*?</think>", "", doc.get("message", {}).get("content", ""), flags=re.S).strip()
    ns = 1e9
    stats = {"total_s": round((doc.get("total_duration") or 0) / ns, 2),
             "load_s": round((doc.get("load_duration") or 0) / ns, 2),
             "prompt_tokens": doc.get("prompt_eval_count"),
             "output_tokens": doc.get("eval_count"),
             "tokens_per_s": round(doc["eval_count"] / (doc["eval_duration"] / ns), 1)
             if doc.get("eval_count") and doc.get("eval_duration") else None}
    return text, stats


def summarize(run_dir, model, url, quiet=False):
    facts = build_facts(run_dir)
    user = "Facts about the run (JSON):\n" + json.dumps(facts, indent=2)
    result = {"run": facts["run"], "model": model, "rule_verdict": facts["rule_verdict"], "facts": facts}
    try:
        t0 = time.time()
        text, stats = ollama_chat(url, model, SYSTEM, user)
        stats["wall_s"] = round(time.time() - t0, 2)
        bad = unverified_numbers(text, facts)
        consistent = bool(ALARM.search(text)) == (facts["rule_verdict"] == "anomalous")
        result.update(ai_text=text, stats=stats, unverified=bad, verified=not bad and bool(text),
                      verdict_consistent=consistent)
    except (urllib.error.URLError, RuntimeError, OSError, ValueError) as exc:
        result.update(ai_text=None, error=str(exc), verified=False)
    result["summary"] = result["ai_text"] if result.get("verified") else template_summary(facts)
    result["source"] = model if result.get("verified") else "fixed template"
    with open(os.path.join(run_dir, "ai-summary.json"), "w") as f:
        json.dump(result, f, indent=2)
    with open(os.path.join(run_dir, "ai-summary.md"), "w") as f:
        f.write(markdown(result))
    if not quiet:
        print(markdown(result))
    return result


def markdown(r):
    f = r["facts"]
    out = [f"# Operator summary, run {r['run']}", "",
           f"**Rule check (fixed rules, not AI): {r['rule_verdict'].upper()}**", "", r["summary"], ""]
    if r.get("verified"):
        st = r["stats"]
        out.append(f"_Written by {r['model']} running offline in Ollama, {st['wall_s']} s. Every number in it "
                   "was checked against the run's data._")
    elif r.get("ai_text"):
        out += [f"_The AI draft from {r['model']} was rejected because it used numbers that are not in the run's "
                f"data ({', '.join(r['unverified'])}). The summary above is the fixed template._", "",
                "### Rejected AI draft", "", r["ai_text"]]
    else:
        out.append(f"_No AI summary ({r.get('error', 'Ollama not reachable')}). The summary above is the fixed template._")
    if f["attack_signatures"] or f["anomalies"]:
        out += ["", "## Findings from the rule check", ""]
        out += [f"- {x}" for x in f["attack_signatures"] + f["anomalies"]]
    out += ["", "<details><summary>Facts given to the model</summary>", "", "```json",
            json.dumps(f, indent=2), "```", "", "</details>", ""]
    return "\n".join(out)


# ---------------------------------------------------------------- comparing models (6.1.2)
def bench(results_dir, models, url):
    runs = sorted(os.path.dirname(p) for p in glob.glob(os.path.join(results_dir, "*", "run-summary.json")))
    if not runs:
        raise SystemExit(f"No run folders with run-summary.json in {results_dir}")
    rows, detail = [], {}
    for model in models:
        print(f"== {model}: warming up (loading the model is not timed)", flush=True)
        try:
            ollama_chat(url, model, "Reply with OK.", "OK?", timeout=900)
        except (urllib.error.URLError, RuntimeError, OSError) as exc:
            print(f"   skipped: {exc}", flush=True)
            rows.append({"model": model, "error": str(exc)})
            continue
        res = []
        for run in runs:
            r = summarize(run, model, url, quiet=True)
            os.makedirs(os.path.join(results_dir, "ai-bench", model.replace(":", "_")), exist_ok=True)
            with open(os.path.join(results_dir, "ai-bench", model.replace(":", "_"), f"{r['run']}.md"), "w") as f:
                f.write(markdown(r))
            res.append(r)
            st = r.get("stats") or {}
            print(f"   {r['run']}: {st.get('wall_s', '-')} s, numbers {'OK' if r.get('verified') else 'REJECTED ' + str(r.get('unverified') or r.get('error'))}, "
                  f"verdict wording {'agrees' if r.get('verdict_consistent') else 'DISAGREES'}", flush=True)
        ok = [r for r in res if r.get("stats")]
        rows.append({
            "model": model, "runs": len(res),
            "median_s": round(statistics.median(r["stats"]["wall_s"] for r in ok), 1) if ok else None,
            "tokens_per_s": round(statistics.median(r["stats"]["tokens_per_s"] for r in ok if r["stats"].get("tokens_per_s")), 1)
            if any(r["stats"].get("tokens_per_s") for r in ok) else None,
            "numbers_ok": sum(bool(r.get("verified")) for r in res),
            "verdict_ok": sum(bool(r.get("verdict_consistent")) for r in res),
            "words": round(statistics.median(len(r["ai_text"].split()) for r in ok if r.get("ai_text")), 0)
            if any(r.get("ai_text") for r in ok) else None,
        })
        detail[model] = [{k: r.get(k) for k in ("run", "rule_verdict", "verified", "unverified", "verdict_consistent", "stats")}
                         for r in res]
    out = ["# Offline AI model comparison (6.1.2)", "",
           f"Each model wrote an operator summary for {len(runs)} saved runs, offline in Ollama at {url}. "
           "Settings: temperature 0, same prompt and facts for every model, model load time not counted.", "",
           "| Model | Runs | Median time per summary (s) | Speed (tokens/s) | Numbers all checked out | "
           "Wording agrees with rule verdict | Median words |", "|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        if r.get("error"):
            out.append(f"| {r['model']} | - | - | - | - | - | skipped: {r['error'][:60]} |")
        else:
            out.append(f"| {r['model']} | {r['runs']} | {r['median_s']} | {r['tokens_per_s']} | "
                       f"{r['numbers_ok']} of {r['runs']} | {r['verdict_ok']} of {r['runs']} | {r['words']} |")
    out += ["", "Each model's summaries are in `ai-bench/<model>/`. \"Numbers all checked out\" means every number "
            "in the summary was found in the facts the model was given; a summary that fails this is rejected in "
            "real use. \"Wording agrees\" is a keyword check: alarm words for anomalous runs, none for normal ones.", ""]
    with open(os.path.join(results_dir, "ai-bench.md"), "w") as f:
        f.write("\n".join(out))
    with open(os.path.join(results_dir, "ai-bench.json"), "w") as f:
        json.dump({"url": url, "runs": [os.path.basename(r) for r in runs], "models": rows, "detail": detail}, f, indent=2)
    print("\n".join(out))
    print(f"Saved: {os.path.join(results_dir, 'ai-bench.md')}")


def main(argv):
    if len(argv) > 1 and argv[1] == "bench":
        ap = argparse.ArgumentParser(prog="ai_summary.py bench")
        ap.add_argument("results_dir")
        ap.add_argument("--models", default=BENCH_MODELS)
        ap.add_argument("--url", default=DEFAULT_URL)
        a = ap.parse_args(argv[2:])
        bench(a.results_dir, [m.strip() for m in a.models.split(",") if m.strip()], a.url)
        return 0
    ap = argparse.ArgumentParser(prog="ai_summary.py")
    ap.add_argument("run_dir")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--url", default=DEFAULT_URL)
    a = ap.parse_args(argv[1:])
    summarize(a.run_dir, a.model, a.url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
