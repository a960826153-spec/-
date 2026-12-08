"""Run a Textract benchmark or build reports from collected responses."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean, median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ocr_v2 import (ALIASES, STATUSES, Line, add_aws_options, call_textract, check_aws_options,
                    describe_error, make_client, normalize, parse_lines, write_json)


ROOT = Path(__file__).resolve().parent
TRUTH = ROOT / "ground_truth.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


def score_field(case, field, observed):
    present = field in case["present_fields"]
    if not present:
        return "correctly_absent" if observed["raw"] is None else "false_positive"
    if observed["raw"] is None:
        return "missing"
    expected = case["expected"][field]
    if expected is None:
        actual = " ".join(normalize(observed["raw"]).split()).casefold()
        printed = " ".join(normalize(case["printed"][field]).split()).casefold()
        return "correct" if actual == printed else "unparseable_or_mismatch"
    if observed["value"] is None:
        return "unparseable_or_mismatch"
    return "correct" if observed["value"] == expected else "value_mismatch"


def summarize(cases, attempts):
    fields = {field: Counter() for field in ALIASES}
    statuses = Counter()
    failures = Counter()
    validation_issues = Counter()
    scenarios = {}
    times = []
    details = []
    mismatch_statuses = 0
    for case in cases:
        document = case["document"]
        response = attempts.get(document)
        if response is None:
            continue
        scenario = scenarios.setdefault(case["scenario"], Counter())
        scenario["attempted"] += 1
        if not response["api_success"]:
            failures[f"API: {response['error']['code']}"] += 1
            scenario["api_failed"] += 1
            continue
        scenario["api_success"] += 1
        if response["elapsed_ms"] is not None:
            times.append(response["elapsed_ms"])
        result = response["result"]
        statuses[result["status"]] += 1
        mismatch_statuses += result["status"] != case["expected_status_from_source"]
        if response["line_count"] == 0:
            failures["No OCR lines"] += 1
        for item in result["issues"]:
            validation_issues[item["code"]] += 1
            if item["code"] == "low_confidence":
                failures["Low confidence"] += 1
        for field in ALIASES:
            observation = result["fields"][field]
            score = score_field(case, field, observation)
            fields[field][score] += 1
            if score not in {"correct", "correctly_absent"}:
                failures[score] += 1
            details.append({
                "document": document, "language": case["language"], "scenario": case["scenario"],
                "field": field, "source_present": field in case["present_fields"],
                "source_printed": case["printed"].get(field), "expected": case["expected"][field],
                "ocr_raw": observation["raw"], "ocr_normalized": observation["value"],
                "confidence": observation["confidence"], "score": score,
                "status": result["status"], "expected_source_status": case["expected_status_from_source"],
            })

    attempted = len(attempts)
    successful = sum(statuses.values())
    totals = Counter()
    per_field = {}
    for field, counts in fields.items():
        expected = sum(counts[key] for key in ("correct", "missing", "value_mismatch",
                                               "unparseable_or_mismatch"))
        totals.update(counts)
        per_field[field] = {**counts, "source_present": expected,
                            "accuracy": fraction(counts["correct"], expected),
                            "ocr_missing_rate": fraction(counts["missing"], expected)}
    expected = sum(item["source_present"] for item in per_field.values())
    return {
        "document_count": len(cases), "attempted": attempted, "api_success": successful,
        "api_failed": attempted - successful, "not_attempted": len(cases) - attempted,
        "api_success_rate": fraction(successful, attempted),
        "field_accuracy": fraction(totals["correct"], expected),
        "field_correct": totals["correct"], "field_expected": expected,
        "ocr_missing_required_rate": fraction(totals["missing"], expected),
        "source_missing_required_rate": fraction(
            totals["correctly_absent"] + totals["false_positive"], successful * len(ALIASES)
        ),
        "per_field": per_field, "failure_events": dict(failures),
        "validation_issue_events": dict(validation_issues),
        "statuses": {status: statuses[status] for status in STATUSES} if successful else {},
        "status_differs_from_source_baseline": mismatch_statuses if successful else None,
        "api_latency_ms": {"count": len(times), "mean": round(mean(times), 2),
                           "median": round(median(times), 2)} if times else None,
        "scenarios": scenarios,
    }, details


def report_charts(output, summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    charts = [
        ("field-accuracy", "Field recognition accuracy", "Correct / source-present fields (%)",
         [(label[0], 100 * summary["per_field"][field]["accuracy"])
          for field, label in ALIASES.items()
          if summary["per_field"][field]["accuracy"] is not None]),
        ("failure-types", "OCR failure events", "Events (API, document or field)",
         sorted(summary["failure_events"].items(), key=lambda item: (-item[1], item[0]))),
        ("case-status", "Case routing status", "Cases with an API response",
         list(summary["statuses"].items())),
    ]
    for name, title, xlabel, values in charts:
        figure, axis = plt.subplots(figsize=(8.8, max(3.5, 1.7 + 0.38 * len(values))),
                                    layout="constrained")
        figure.set_facecolor("#f8fafc")
        axis.set_facecolor("#f8fafc")
        axis.set_title(title, loc="left", fontsize=17, weight="bold", color="#182a42", pad=16)
        if summary.get("measurement") == "AWS_TEXTRACT_OFFLINE_REPLAY":
            figure.suptitle("Saved AWS responses | offline parser replay",
                            x=0.015, ha="left", fontsize=10, color="#475569")
        for spine in axis.spines.values():
            spine.set_visible(False)
        if values:
            labels, numbers = zip(*values)
            bars = axis.barh(labels, numbers, color="#176b78")
            axis.bar_label(bars, fmt="%.1f%%" if name == "field-accuracy" else "%d", padding=5)
            axis.set_xlim(0, 113 if name == "field-accuracy" else max(1, max(numbers) * 1.2))
            if name == "field-accuracy":
                axis.set_xticks(range(0, 101, 20))
            axis.invert_yaxis()
            axis.set_xlabel(xlabel)
            axis.set_axisbelow(True)
            axis.grid(axis="x", alpha=0.2)
        else:
            axis.set_xticks([])
            axis.set_yticks([])
            if summary["attempted"] == 0:
                message = "PENDING  |  No AWS OCR calls executed"
            elif name == "failure-types":
                message = "No failure events recorded"
            else:
                message = "No eligible observations"
            axis.text(0.5, 0.47, message, ha="center", va="center",
                      color="#475569", transform=axis.transAxes, fontsize=12)
        figure.savefig(output / f"{name}.png", dpi=160)
        plt.close(figure)


def build_reports(output, cases, *, charts_required=True):
    responses = output / "responses"
    attempts = {
        case["document"]: read_json(responses / (case["document"] + ".json"))
        for case in cases if (responses / (case["document"] + ".json")).is_file()
    }
    summary, details = summarize(cases, attempts)
    summary["measurement"] = "AWS_TEXTRACT" if attempts else "PENDING"
    if (output / "run.json").is_file():
        summary["run"] = read_json(output / "run.json")
        if summary["run"].get("replayed_from_saved_aws_lines"):
            summary["measurement"] = "AWS_TEXTRACT_OFFLINE_REPLAY"
    write_json(output / "summary.json", summary)
    if details:
        with (output / "field-comparison.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, details[0])
            writer.writeheader()
            writer.writerows(details)
    try:
        report_charts(output, summary)
    except ModuleNotFoundError as exc:
        if exc.name != "matplotlib":
            raise
        if charts_required:
            raise SystemExit("Install matplotlib, then regenerate charts with the report command.") from exc
        print("Responses and metrics saved. Install matplotlib and run report to build charts.",
              file=sys.stderr)
    print(f"Documents: {len(cases)}, attempted: {len(attempts)}, "
          f"API success: {summary['api_success']} | {output}")
    return summary


def replay_batch(source, output, cases):
    run = read_json(source / "run.json")
    if run.get("sources") != {case["document"]: case["sha256"] for case in cases}:
        raise ValueError("Saved responses and the current ground truth describe different PDFs.")
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "run.json", {**run, "replayed_from_saved_aws_lines": True})
    for case in cases:
        filename = case["document"] + ".json"
        original = source / "responses" / filename
        if not original.is_file():
            continue
        record = read_json(original)
        if record["api_success"]:
            lines = [Line(**line) for line in record["lines"]]
            record["result"], record["parse_line_order"] = parse_lines(
                lines, run["confidence_threshold"]
            )
        write_json(output / "responses" / filename, record)
    return build_reports(output, cases)


def run_batch(args, cases):
    output = args.output
    client = make_client(args.region)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "run.json", {
        "started_utc": datetime.now(timezone.utc).isoformat(), "region": args.region,
        "bucket": args.bucket, "prefix": args.prefix, "mode": args.mode,
        "confidence_threshold": args.confidence,
        "sources": {case["document"]: case["sha256"] for case in cases},
    })
    for case in cases:
        filename = case["document"]
        key = f"{args.prefix.rstrip('/')}/{filename}"
        started = perf_counter()
        try:
            result = call_textract(client, args.bucket, key, args.mode, args.confidence)
        except Exception as exc:
            result = {"api_success": False, "mode": args.mode, "bucket": args.bucket,
                      "key": key, "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                      "error": describe_error(exc)}
        write_json(output / "responses" / (filename + ".json"), result)
        status = result["result"]["status"] if result["api_success"] else result["error"]["code"]
        print(f"{filename}  {status}", flush=True)
        if not result["api_success"] and result["error"]["code"] in {
            "NoCredentialsError", "PartialCredentialsError", "AccessDeniedException",
            "ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException",
            "EndpointConnectionError",
        }:
            break
    summary = build_reports(output, cases, charts_required=False)
    return 0 if summary["api_success"] == len(cases) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    batch = commands.add_parser("run", help="Run one request per PDF in the benchmark")
    add_aws_options(batch)
    batch.add_argument("--prefix", required=True, help="S3 prefix containing the synthetic PDFs")
    batch.add_argument("--output", required=True, type=Path)
    for name in ("pending", "report"):
        command = commands.add_parser(name, help="Generate charts without AWS calls")
        command.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("compare", help="Compare a single synthetic OCR response")
    compare.add_argument("response", type=Path)
    replay = commands.add_parser("replay", help="Apply the current parser to saved AWS responses")
    replay.add_argument("--source", required=True, type=Path)
    replay.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    cases = read_json(TRUTH)
    if args.command == "run":
        check_aws_options(batch, args)
        if not args.prefix.strip("/ "):
            batch.error("--prefix must identify a dedicated S3 prefix")
        if args.output.exists():
            batch.error("--output already exists. Choose a new output directory.")
        return run_batch(args, cases)
    if args.command == "compare":
        response = read_json(args.response)
        filename = response["key"].rsplit("/", 1)[-1]
        case = next((item for item in cases if item["document"] == filename), None)
        if case is None:
            compare.error("The response key does not identify a synthetic PDF in ground_truth.json.")
        if not response["api_success"]:
            print(json.dumps(response["error"], ensure_ascii=False, indent=2))
            return 1
        _, details = summarize([case], {filename: response})
        print(json.dumps(details, ensure_ascii=False, indent=2))
        return 0
    if args.command == "replay":
        replay_batch(args.source, args.output, cases)
        return 0
    if args.command == "pending":
        args.output.mkdir(parents=True, exist_ok=False)
    elif not args.output.is_dir():
        parser.error("The report directory must exist.")
    build_reports(args.output, cases)
    return 0


if __name__ == "__main__":
    sys.exit(main())
