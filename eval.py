"""Measure the drafting step on labelled_sample.jsonl and write output/eval.md.

python eval.py --input data --output output [--offline] [--provider ollama] [--runs 3] [--name eval.md]
Every number in the report is computed here.
"""
import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from drafting import draft_text
from llm import ConfigError, load_config


def run_once(samples, areas, cfg):
    results = []
    for s in samples:
        start = time.perf_counter()
        d = draft_text(s["experience"], s["project_idea"], areas, cfg)
        results.append({"sample": s, "draft": d, "seconds": time.perf_counter() - start})
    return results


def tag_scores(results):
    tp = fp = fn = exact = 0
    for r in results:
        got, want = set(r["draft"]["tags"]), set(r["sample"]["expected_tags"])
        tp, fp, fn = tp + len(got & want), fp + len(got - want), fn + len(want - got)
        exact += got == want
    p = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": rec, "f1": 2 * p * rec / (p + rec) if p + rec else 0.0,
            "exact": exact / len(results)}


def review_scores(results):
    tp = sum(r["draft"]["needs_review"] and r["sample"]["expected_needs_review"] for r in results)
    fp = sum(r["draft"]["needs_review"] and not r["sample"]["expected_needs_review"] for r in results)
    fn = sum(not r["draft"]["needs_review"] and r["sample"]["expected_needs_review"] for r in results)
    correct = sum(r["draft"]["needs_review"] == r["sample"]["expected_needs_review"] for r in results)
    return {"tp": tp, "fp": fp, "fn": fn, "accuracy": correct / len(results),
            "precision": tp / (tp + fp) if tp + fp else 0.0, "recall": tp / (tp + fn) if tp + fn else 0.0}


def fmt_time(seconds):
    return f"{seconds * 1000:.2f} ms" if seconds < 0.1 else f"{seconds:.2f} s"


def pct(x):
    return f"{x * 100:.1f}%"


def build_report(runs, cfg, offline, samples):
    first = runs[0]
    label = "offline keywords" if offline else f"{cfg['model']} via {cfg['base_url']}"
    lines = [f"# Drafting evaluation", "",
             f"- Drafter: **{label}**", f"- Samples: {len(samples)}, runs: {len(runs)}",
             f"- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]

    lines += ["## Match with the staff member's labels (per run)", "",
              "| Run | Tag precision | Tag recall | Tag F1 | Exact tag set | needs_review accuracy | needs_review precision | needs_review recall | Model fallbacks |",
              "|---|---|---|---|---|---|---|---|---|"]
    for i, results in enumerate(runs, 1):
        t, n = tag_scores(results), review_scores(results)
        fallbacks = sum(r["draft"]["drafted_by"] == "offline-fallback" for r in results)
        lines.append(f"| {i} | {pct(t['precision'])} | {pct(t['recall'])} | {pct(t['f1'])} | {pct(t['exact'])} | "
                     f"{pct(n['accuracy'])} | {pct(n['precision'])} | {pct(n['recall'])} | {fallbacks} |")
    n = review_scores(first)
    lines += ["", f"needs_review in run 1: {n['tp']} correctly flagged, {n['fp']} flagged but not needed, "
                 f"{n['fn']} needed but missed.", ""]

    lines += ["## Cases that go wrong (run 1)", "", "| Sample | Problem | Experience (shortened) |", "|---|---|---|"]
    wrong = 0
    for r in first:
        s, d = r["sample"], r["draft"]
        got, want = set(d["tags"]), set(s["expected_tags"])
        problems = []
        if got - want:
            problems.append("extra tags: " + ", ".join(sorted(got - want)))
        if want - got:
            problems.append("missing tags: " + ", ".join(sorted(want - got)))
        if d["needs_review"] != s["expected_needs_review"]:
            problems.append("flagged for review" if d["needs_review"] else "NOT flagged but staff wanted review")
        if problems:
            wrong += 1
            text = (s["experience"] or "(empty)")[:70].replace("|", "/")
            lines.append(f"| {s['sample_id']} | {'; '.join(problems)} | {text} |")
    if not wrong:
        lines.append("| - | none | - |")

    unstable_tags = unstable_flag = 0
    unstable_ids = []
    for i, s in enumerate(samples):
        tag_sets = {frozenset(run[i]["draft"]["tags"]) for run in runs}
        flags = {run[i]["draft"]["needs_review"] for run in runs}
        unstable_tags += len(tag_sets) > 1
        unstable_flag += len(flags) > 1
        if len(tag_sets) > 1 or len(flags) > 1:
            unstable_ids.append(s["sample_id"])
    f1s = [tag_scores(r)["f1"] for r in runs]
    lines += ["", "## Change between runs", "",
              f"- Samples whose tags differ between runs: {unstable_tags} of {len(samples)}",
              f"- Samples whose needs_review differs between runs: {unstable_flag} of {len(samples)}",
              f"- Tag F1 across runs: min {pct(min(f1s))}, max {pct(max(f1s))}, spread {pct(max(f1s) - min(f1s))}",
              f"- Unstable samples: {', '.join(unstable_ids) if unstable_ids else 'none'}", ""]

    times = [r["seconds"] for run in runs for r in run]
    times_sorted = sorted(times)
    p95 = times_sorted[min(len(times_sorted) - 1, int(len(times_sorted) * 0.95))]
    lines += ["## Time per draft", "",
              f"- Drafts timed: {len(times)}",
              f"- Mean {fmt_time(statistics.mean(times))}, median {fmt_time(statistics.median(times))}, "
              f"p95 {fmt_time(p95)}, max {fmt_time(max(times))}", ""]
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description="Evaluate the drafting step")
    p.add_argument("--input", default="data")
    p.add_argument("--output", default="output")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--provider", choices=["env", "ollama"], default="env")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--name", default="eval.md", help="report file name inside the output folder")
    args = p.parse_args(argv)

    cfg = None
    if not args.offline:
        try:
            cfg = load_config(args.provider)
        except ConfigError as e:
            print(f"Config error: {e}", file=sys.stderr)
            return 2
    in_dir, out_dir = Path(args.input), Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    areas = json.loads((in_dir / "areas.json").read_text(encoding="utf-8"))["areas"]
    samples = [json.loads(l) for l in (in_dir / "labelled_sample.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    runs = []
    for i in range(args.runs):
        print(f"run {i + 1}/{args.runs}")
        runs.append(run_once(samples, areas, cfg))
    report = build_report(runs, cfg, args.offline, samples)
    (out_dir / args.name).write_text(report, encoding="utf-8")
    print(f"wrote {out_dir / args.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
