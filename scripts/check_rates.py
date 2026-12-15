#!/usr/bin/env python3
"""Stop a bad rate publish before it is pushed.

Compares a candidate rates.json.gz to the last published file and checks
three things:

1. Row counts per series (TRUCK, RAIL, CUSTOMER, ECA) did not fall past
   max_drop_pct in scripts/rate_check_config.json.
2. Required columns are present and not blank, and each row has a price.
3. Golden lanes in scripts/golden_lanes.json still quote within tolerance.

Exit 0 when the file is safe to publish. Exit 1 with a report when it is not.
"""

from __future__ import annotations

import argparse
import gzip
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPTS / "rate_check_config.json"
CANDIDATE_NAME = "rates.json.gz"

SERIES = (
    ("TRUCK", "rates", "TRUCK"),
    ("RAIL", "rates", "RAIL"),
    ("INTERMODAL", "rates", "INTERMODAL"),
    ("CUSTOMER", "customer_rates", None),
    ("ECA", "eca_rates", None),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate",
        type=Path,
        default=ROOT / CANDIDATE_NAME,
        help="New rates file to check (default: rates.json.gz in the repo root).",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Last published rates file. Overrides --baseline-ref and git HEAD.",
    )
    parser.add_argument(
        "--baseline-ref",
        help="Git revision whose rates.json.gz is the last published file.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Thresholds and required-column rules.",
    )
    args = parser.parse_args(argv)

    problems: list[str] = []
    config = load_json(args.config, problems, "config")
    if config is None:
        return report(args.candidate, None, problems)

    candidate = load_rates(args.candidate, problems, "candidate")
    baseline_label, baseline = resolve_baseline(args, problems)
    if candidate is None or baseline is None or not isinstance(config, dict):
        return report(args.candidate, baseline_label, problems)

    print("Rate check")
    print(f"  candidate: {args.candidate}")
    print(f"  baseline:  {baseline_label}")
    print(f"  config:    {args.config}")
    print()

    check_counts(candidate, baseline, config, problems)
    check_columns(candidate, config, problems)
    check_golden_lanes(candidate, config, problems)
    return report(args.candidate, baseline_label, problems)


def resolve_baseline(args: argparse.Namespace, problems: list[str]) -> tuple[str, dict | None]:
    if args.baseline and args.baseline_ref:
        problems.append("Pass only one of --baseline and --baseline-ref.")
        return ("(not loaded)", None)
    if args.baseline:
        label = str(args.baseline)
        return (label, load_rates(args.baseline, problems, "baseline"))
    ref = args.baseline_ref or "HEAD"
    label = f"git {ref}:{CANDIDATE_NAME}"
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(ROOT), "show", f"{ref}:{CANDIDATE_NAME}"],
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        problems.append("git is not on PATH, so the last published file could not be read.")
        return (label, None)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", "replace").strip()
        problems.append(f"Could not read {CANDIDATE_NAME} at git revision {ref}.")
        if detail:
            problems.append(detail)
        return (label, None)
    return (label, parse_rates(raw, problems, f"git revision {ref}"))


def load_rates(path: Path, problems: list[str], label: str) -> dict | None:
    if not path.is_file():
        problems.append(f"{label} file not found: {path}")
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        problems.append(f"Could not read {label} file {path}: {exc}")
        return None
    return parse_rates(raw, problems, f"{label} file {path}")


def parse_rates(raw: bytes, problems: list[str], label: str) -> dict | None:
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, gzip.BadGzipFile, UnicodeError, json.JSONDecodeError) as exc:
        problems.append(f"{label} is not a gzip-compressed JSON rates file: {exc}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("rates"), list):
        problems.append(f"{label} has no rates array.")
        return None
    return data


def load_json(path: Path, problems: list[str], label: str) -> dict | list | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        problems.append(f"Could not read {label} {path}: {exc}")
        return None
    if not isinstance(data, (dict, list)):
        problems.append(f"{label} {path} must be a JSON object.")
        return None
    return data


def series_count(data: dict, table: str, mode: str | None) -> int:
    rows = data.get(table) or []
    if not isinstance(rows, list):
        return 0
    if mode is None:
        return len(rows)
    total = 0
    for row in rows:
        if isinstance(row, list) and row and str(row[0]).strip().upper() == mode:
            total += 1
    return total


def check_counts(candidate: dict, baseline: dict, config: dict, problems: list[str]) -> None:
    limits = config.get("max_drop_pct")
    if not isinstance(limits, dict) or "TRUCK" not in limits or "RAIL" not in limits:
        problems.append("rate_check_config.json max_drop_pct must set TRUCK and RAIL.")
        return
    print("Row counts (candidate vs last published)")
    for name, table, mode in SERIES:
        new_count = series_count(candidate, table, mode)
        old_count = series_count(baseline, table, mode)
        limit = limits.get(name)
        drop = old_count - new_count
        drop_pct = (drop / old_count * 100.0) if old_count > 0 and drop > 0 else 0.0
        status = "ok"
        limit_pct = None
        if limit is None:
            status = "not checked"
            limit_pct = None
        else:
            try:
                limit_pct = float(limit)
            except (TypeError, ValueError):
                problems.append(f"max_drop_pct.{name} is not a number.")
                status = "BAD CONFIG"
                limit_pct = None
            if limit_pct is not None and drop_pct - limit_pct > 1e-9:
                status = "FAIL"
                problems.append(
                    f"{name} row count fell from {old_count:,} to {new_count:,} "
                    f"({drop_pct:.2f}% drop). Limit is {limit_pct:g}% "
                    f"(max_drop_pct.{name} in scripts/rate_check_config.json)."
                )
        if old_count == 0:
            change = "n/a" if new_count else "0.00%"
        else:
            delta_pct = (new_count - old_count) / old_count * 100.0
            change = "0.00%" if abs(delta_pct) < 1e-9 else f"{delta_pct:+.2f}%"
        limit_text = "n/a" if limit_pct is None else f"{limit_pct:g}%"
        print(
            f"  {name:<10} {old_count:>8,} -> {new_count:<8,}  {change:>8}  "
            f"limit {limit_text:<6}  {status}"
        )
    print()


def column_rules(config: dict, table: str) -> dict | None:
    tables = config.get("rate_tables")
    if not isinstance(tables, dict):
        return None
    rules = tables.get(table)
    return rules if isinstance(rules, dict) else None


def cell(row: list, columns: dict, name: str):
    index = columns.get(name)
    if not isinstance(index, int) or index < 0 or index >= len(row):
        return None
    return row[index]


def is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def has_city_state(value) -> bool:
    if is_blank(value):
        return False
    parts = [part.strip() for part in str(value).split(",")]
    return len(parts) >= 2 and bool(parts[0]) and bool(parts[1])


def positive(value) -> bool:
    if is_blank(value):
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def check_columns(candidate: dict, config: dict, problems: list[str]) -> None:
    columns = config.get("columns")
    if not isinstance(columns, dict):
        problems.append("rate_check_config.json is missing the columns map.")
        return
    print("Required columns")
    total_bad = 0
    for table in ("rates", "customer_rates", "eca_rates"):
        rules = column_rules(config, table)
        rows = candidate.get(table)
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            problems.append(f"{table} is not an array.")
            print(f"  {table}: FAIL (not an array)")
            continue
        if rules is None:
            problems.append(f"rate_check_config.json has no rules for {table}.")
            continue
        bad = column_problems(rows, columns, rules, table)
        total_bad += len(bad)
        if bad:
            print(f"  {table}: FAIL ({len(bad):,} row(s))")
            for line in bad[:12]:
                print(f"    {line}")
            if len(bad) > 12:
                print(f"    ... {len(bad) - 12:,} more")
            problems.extend(bad[:12])
            if len(bad) > 12:
                problems.append(f"{table}: {len(bad) - 12:,} more rows failed the column check.")
        else:
            print(f"  {table}: ok ({len(rows):,} rows)")
    if total_bad and total_bad > 12:
        pass
    print()


def column_problems(rows: list, columns: dict, rules: dict, table: str) -> list[str]:
    found: list[str] = []
    try:
        min_columns = int(rules["min_columns"])
    except (KeyError, TypeError, ValueError):
        return [f"{table}: min_columns is missing from the config."]
    allowed_modes = {str(m).upper() for m in rules.get("allowed_modes") or []}
    allowed_uom = {str(m).upper() for m in rules.get("allowed_uom") or []}
    require_nonblank = list(rules.get("require_nonblank") or [])
    require_city_state = list(rules.get("require_city_state") or [])
    require_one_positive = list(rules.get("require_one_positive") or [])
    for name in require_nonblank + require_city_state + require_one_positive + ["mode", "uom"]:
        if name not in columns:
            return [f"{table}: column {name} is not in the columns map."]
    for index, row in enumerate(rows):
        if not isinstance(row, list):
            found.append(f"{table} row {index}: not a list of columns.")
            continue
        if len(row) < min_columns:
            found.append(
                f"{table} row {index}: {len(row)} columns; {min_columns} required "
                f"(mode, uom, rate, flat, currency, equip, and the location fields)."
            )
            continue
        mode = cell(row, columns, "mode")
        uom = cell(row, columns, "uom")
        mode_text = "" if is_blank(mode) else str(mode).strip().upper()
        uom_text = "" if is_blank(uom) else str(uom).strip().upper()
        if mode_text and allowed_modes and mode_text not in allowed_modes:
            found.append(f"{table} row {index}: mode {mode!r} is not one of {sorted(allowed_modes)}.")
        if uom_text and allowed_uom and uom_text not in allowed_uom:
            found.append(f"{table} row {index}: uom {uom!r} is not one of {sorted(allowed_uom)}.")
        for name in require_nonblank:
            if is_blank(cell(row, columns, name)):
                found.append(f"{table} row {index}: {name} is blank.")
        for name in require_city_state:
            val = cell(row, columns, name)
            if is_blank(val) and name in require_nonblank:
                continue
            if not has_city_state(val):
                found.append(f"{table} row {index}: {name} {val!r} must contain 'CITY,ST'.")
        if require_one_positive and not any(positive(cell(row, columns, name)) for name in require_one_positive):
            joined = " or ".join(require_one_positive)
            found.append(f"{table} row {index}: {joined} is missing or not a positive number.")
    return found


def norm(value) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def check_golden_lanes(candidate: dict, config: dict, problems: list[str]) -> None:
    relative = config.get("golden_lanes") or "golden_lanes.json"
    path = Path(relative)
    if not path.is_absolute():
        path = SCRIPTS / path
    try:
        default_tolerance = float(config["golden_tolerance_pct"])
    except (KeyError, TypeError, ValueError):
        problems.append("golden_tolerance_pct must be a number in scripts/rate_check_config.json.")
        return
    payload = load_json(path, problems, "golden lanes")
    if not isinstance(payload, dict):
        if payload is not None:
            problems.append(f"{path} must be a JSON object with a lanes array.")
        return
    lanes = payload.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        problems.append(f"{path} has no lanes.")
        return
    columns = config.get("columns")
    if not isinstance(columns, dict):
        return
    rows: list[list] = []
    for table in ("rates", "customer_rates"):
        table_rows = candidate.get(table) or []
        if isinstance(table_rows, list):
            rows.extend(row for row in table_rows if isinstance(row, list))
    print(f"Golden lanes (tolerance {default_tolerance:g}%)")
    for lane in lanes:
        if not isinstance(lane, dict):
            problems.append("A golden lane entry is not an object.")
            continue
        message, status = compare_lane(lane, rows, columns, default_tolerance)
        print(f"  {status:<4} {message}")
        if status == "FAIL":
            problems.append(message)
    print()


def compare_lane(lane: dict, rows: list[list], columns: dict, default_tolerance: float) -> tuple[str, str]:
    name = str(lane.get("name") or "(unnamed lane)")
    required = ("mode", "origin", "destination", "equip", "currency", "expected_flat")
    missing = [key for key in required if key not in lane]
    if missing:
        return (f"{name}: fixture is missing {', '.join(missing)}.", "FAIL")
    try:
        expected = float(lane["expected_flat"])
        tolerance = float(lane.get("tolerance_pct", default_tolerance))
    except (TypeError, ValueError):
        return (f"{name}: expected_flat or tolerance_pct is not a number.", "FAIL")
    want = {
        "mode": norm(lane["mode"]),
        "origLoc": norm(lane["origin"]),
        "destLoc": norm(lane["destination"]),
        "equip": norm(lane["equip"]),
        "customer": norm(lane.get("customer", "")),
        "currency": norm(lane["currency"]),
    }
    cheapest: float | None = None
    matches = 0
    for row in rows:
        if any(norm(cell(row, columns, key)) != value for key, value in want.items()):
            continue
        price = cell(row, columns, "flat")
        if not positive(price):
            continue
        matches += 1
        amount = float(price)
        if cheapest is None or amount < cheapest:
            cheapest = amount
    where = (
        f"{want['mode']} {lane['origin']} -> {lane['destination']} "
        f"equip {lane['equip']}"
        + (f" customer {lane.get('customer')}" if norm(lane.get("customer", "")) else "")
    )
    if cheapest is None:
        return (
            f"{name}: no row left for {where}. "
            f"Expected flat {expected:,.2f} {want['currency']}.",
            "FAIL",
        )
    if expected == 0:
        moved = 0.0 if cheapest == 0 else float("inf")
    else:
        moved = abs(cheapest - expected) / abs(expected) * 100.0
    if moved - tolerance > 1e-9:
        return (
            f"{name}: cheapest flat is {cheapest:,.2f} {want['currency']} "
            f"vs expected {expected:,.2f} ({moved:.2f}% move, limit {tolerance:g}%). "
            f"{matches} matching row(s). {where}. "
            "Update expected_flat in scripts/golden_lanes.json if this change is real.",
            "FAIL",
        )
    return (
        f"{name}: {cheapest:,.2f} {want['currency']} "
        f"({moved:.2f}% from {expected:,.2f}, {matches} row(s))",
        "ok",
    )


def report(candidate: Path, baseline_label: str | None, problems: list[str]) -> int:
    print("=" * 64)
    if problems:
        print("RATE CHECK FAILED")
        print("This file must not be published.")
        if baseline_label:
            print(f"Candidate: {candidate}")
            print(f"Baseline:  {baseline_label}")
        print()
        for problem in problems:
            print(f"- {problem}")
        print()
        print("Adjust a real change in scripts/rate_check_config.json")
        print("or scripts/golden_lanes.json, then run the check again.")
        print("=" * 64)
        return 1
    print("RATE CHECK PASSED")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    sys.exit(main())
