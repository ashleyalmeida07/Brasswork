"""Measure the drafting step on labelled_sample.jsonl and write output/eval.md.

Example:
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
    """Run the drafter once on every labelled sample and time each draft."""
    results = []
    for sample in samples:
        start_time = time.perf_counter()
        draft = draft_text(sample["experience"], sample["project_idea"], areas, cfg)
        elapsed = time.perf_counter() - start_time
        results.append({
            "sample": sample,
            "draft": draft,
            "seconds": elapsed,
        })
    return results


def tag_scores(results):
    """Compute tag precision, recall, F1, and exact-set match across samples."""
    true_positives = 0
    false_positives = 0
    false_negatives = 0
    exact_matches = 0

    for item in results:
        got = set(item["draft"]["tags"])
        want = set(item["sample"]["expected_tags"])

        true_positives += len(got & want)
        false_positives += len(got - want)
        false_negatives += len(want - got)
        if got == want:
            exact_matches += 1

    if true_positives + false_positives > 0:
        precision = true_positives / (true_positives + false_positives)
    else:
        precision = 0.0

    if true_positives + false_negatives > 0:
        recall = true_positives / (true_positives + false_negatives)
    else:
        recall = 0.0

    if precision + recall > 0:
        f1 = (2 * precision * recall) / (precision + recall)
    else:
        f1 = 0.0

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "exact": exact_matches / len(results),
    }


def review_scores(results):
    """Compute accuracy, precision, and recall for the needs_review flag."""
    true_positives = 0
    false_positives = 0
    false_negatives = 0
    correct = 0

    for item in results:
        got_flag = bool(item["draft"]["needs_review"])
        want_flag = bool(item["sample"]["expected_needs_review"])

        if got_flag == want_flag:
            correct += 1
        if got_flag and want_flag:
            true_positives += 1
        elif got_flag and not want_flag:
            false_positives += 1
        elif not got_flag and want_flag:
            false_negatives += 1

    if true_positives + false_positives > 0:
        precision = true_positives / (true_positives + false_positives)
    else:
        precision = 0.0

    if true_positives + false_negatives > 0:
        recall = true_positives / (true_positives + false_negatives)
    else:
        recall = 0.0

    return {
        "tp": true_positives,
        "fp": false_positives,
        "fn": false_negatives,
        "accuracy": correct / len(results),
        "precision": precision,
        "recall": recall,
    }


def fmt_time(seconds):
    """Format duration cleanly in milliseconds or seconds."""
    if seconds < 0.1:
        return f"{seconds * 1000:.2f} ms"
    return f"{seconds:.2f} s"


def pct(value):
    """Format a 0..1 ratio as a percentage string."""
    return f"{value * 100:.1f}%"


def build_report(runs, cfg, offline, samples):
    """Build the Markdown evaluation report from all runs."""
    first_run = runs[0]
    if offline:
        label = "offline keywords"
    else:
        label = f"{cfg['model']} via {cfg['base_url']}"

    now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# Drafting evaluation",
        "",
        f"- Drafter: **{label}**",
        f"- Samples: {len(samples)}, runs: {len(runs)}",
        f"- Generated: {now_text}",
        "",
        "## Match with the staff member's labels (per run)",
        "",
        "| Run | Tag precision | Tag recall | Tag F1 | Exact tag set | "
        "needs_review accuracy | needs_review precision | needs_review recall | Model fallbacks |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for run_number, results in enumerate(runs, start=1):
        t = tag_scores(results)
        n = review_scores(results)

        fallbacks = 0
        for item in results:
            if item["draft"]["drafted_by"] == "offline-fallback":
                fallbacks += 1

        lines.append(
            f"| {run_number} | {pct(t['precision'])} | {pct(t['recall'])} | {pct(t['f1'])} | {pct(t['exact'])} | "
            f"{pct(n['accuracy'])} | {pct(n['precision'])} | {pct(n['recall'])} | {fallbacks} |"
        )

    first_review = review_scores(first_run)
    lines.append("")
    lines.append(
        f"needs_review in run 1: {first_review['tp']} correctly flagged, "
        f"{first_review['fp']} flagged but not needed, {first_review['fn']} needed but missed."
    )
    lines.append("")
    lines.append("## Cases that go wrong (run 1)")
    lines.append("")
    lines.append("| Sample | Problem | Experience (shortened) |")
    lines.append("|---|---|---|")

    wrong_count = 0
    for item in first_run:
        sample = item["sample"]
        draft = item["draft"]
        got = set(draft["tags"])
        want = set(sample["expected_tags"])

        problems = []
        extra_tags = sorted(got - want)
        if extra_tags:
            problems.append("extra tags: " + ", ".join(extra_tags))

        missing_tags = sorted(want - got)
        if missing_tags:
            problems.append("missing tags: " + ", ".join(missing_tags))

        if draft["needs_review"] != sample["expected_needs_review"]:
            if draft["needs_review"]:
                problems.append("flagged for review")
            else:
                problems.append("NOT flagged but staff wanted review")

        if problems:
            wrong_count += 1
            experience_text = sample["experience"] or "(empty)"
            short_text = experience_text[:70].replace("|", "/")
            problem_text = "; ".join(problems)
            lines.append(f"| {sample['sample_id']} | {problem_text} | {short_text} |")

    if wrong_count == 0:
        lines.append("| - | none | - |")

    unstable_tags = 0
    unstable_flags = 0
    unstable_ids = []

    for index, sample in enumerate(samples):
        tag_sets = set()
        flags = set()
        for run in runs:
            tag_sets.add(frozenset(run[index]["draft"]["tags"]))
            flags.add(run[index]["draft"]["needs_review"])

        if len(tag_sets) > 1:
            unstable_tags += 1
        if len(flags) > 1:
            unstable_flags += 1
        if len(tag_sets) > 1 or len(flags) > 1:
            unstable_ids.append(sample["sample_id"])

    f1_scores = []
    for run in runs:
        f1_scores.append(tag_scores(run)["f1"])

    min_f1 = min(f1_scores)
    max_f1 = max(f1_scores)
    spread_f1 = max_f1 - min_f1

    if unstable_ids:
        unstable_text = ", ".join(unstable_ids)
    else:
        unstable_text = "none"

    lines.extend([
        "",
        "## Change between runs",
        "",
        f"- Samples whose tags differ between runs: {unstable_tags} of {len(samples)}",
        f"- Samples whose needs_review differs between runs: {unstable_flags} of {len(samples)}",
        f"- Tag F1 across runs: min {pct(min_f1)}, max {pct(max_f1)}, spread {pct(spread_f1)}",
        f"- Unstable samples: {unstable_text}",
        "",
    ])

    times = []
    for run in runs:
        for item in run:
            times.append(item["seconds"])

    times_sorted = sorted(times)
    p95_index = min(len(times_sorted) - 1, int(len(times_sorted) * 0.95))
    p95_time = times_sorted[p95_index]

    lines.extend([
        "## Time per draft",
        "",
        f"- Drafts timed: {len(times)}",
        f"- Mean {fmt_time(statistics.mean(times))}, median {fmt_time(statistics.median(times))}, "
        f"p95 {fmt_time(p95_time)}, max {fmt_time(max(times))}",
        "",
    ])
    return "\n".join(lines)


def main(argv=None):
    """Run evaluation and write the Markdown report."""
    parser = argparse.ArgumentParser(description="Evaluate the drafting step")
    parser.add_argument("--input", default="data")
    parser.add_argument("--output", default="output")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--provider", choices=["env", "ollama"], default="env")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--name", default="eval.md", help="report file name inside the output folder")
    args = parser.parse_args(argv)

    cfg = None
    if not args.offline:
        try:
            cfg = load_config(args.provider)
        except ConfigError as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            return 2

    in_dir = Path(args.input)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    areas_doc = json.loads((in_dir / "areas.json").read_text(encoding="utf-8"))
    areas = areas_doc["areas"]

    samples = []
    sample_lines = (in_dir / "labelled_sample.jsonl").read_text(encoding="utf-8").splitlines()
    for line in sample_lines:
        if line.strip():
            samples.append(json.loads(line))

    runs = []
    for i in range(args.runs):
        print(f"run {i + 1}/{args.runs}")
        runs.append(run_once(samples, areas, cfg))

    report = build_report(runs, cfg, args.offline, samples)
    report_path = out_dir / args.name
    report_path.write_text(report, encoding="utf-8")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
