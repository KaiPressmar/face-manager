#!/usr/bin/env python3
"""Generate each difficult library state from scripts/clustering-scenarios.json and measure its clustering.

    python scripts/run-clustering-scenarios.py WORK_DIR [--only NAME ...] [--jobs N] [--seed S]

For every scenario this runs ``scripts/scale-library.py`` with the scenario's size, difficulty and
shapes, then ``scripts/evaluate-scale-clustering.py`` on the result, and prints one summary table.
Each scenario's full measurement stays in WORK_DIR/<name>.json. The libraries are synthetic; nothing
outside WORK_DIR is written.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "scripts" / "clustering-scenarios.json"


def run_one(name: str, spec: dict, work: Path, seed: int, reuse: bool = False) -> dict:
    library = work / name
    shapes = work / f"{name}.shapes.json"
    shapes.write_text(json.dumps(spec.get("shapes", {})), encoding="utf-8")
    log = (work / f"{name}.log").open("w", encoding="utf-8")
    generate = [
        sys.executable,
        str(ROOT / "scripts" / "scale-library.py"),
        str(library),
        "--force",
        "--size",
        spec.get("size", "small"),
        "--seed",
        str(seed),
        "--workers",
        "1",
        "--shapes",
        str(shapes),
    ]
    if spec.get("difficulty", "normal") != "normal":
        generate += ["--difficulty", spec["difficulty"]]
    if not (reuse and (library / "truth.npz").is_file()):
        shutil.rmtree(library, ignore_errors=True)  # a library of this runner, possibly half-written
        subprocess.run(generate, check=True, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    out = work / f"{name}.json"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "evaluate-scale-clustering.py"), str(library), "--json", str(out)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=log,
        cwd=ROOT,
    )
    return json.loads(out.read_text(encoding="utf-8"))


def summary_row(name: str, result: dict) -> list[str]:
    pool, pro, outliers, groups = (
        result.get(key, {}) for key in ("pool", "pro_person", "outliers", "group_suggestions")
    )

    def value(number, digits=3):
        return "-" if number is None else f"{number:.{digits}f}"

    merges = pool.get("merged_identity_pairs", {})
    wrong = pro.get("wrong_by_cause", {})
    return [
        name,
        str(pool.get("faces", 0)),
        value(pool.get("bcubed_precision")),
        value(pool.get("bcubed_recall")),
        value(pool.get("false_assignment_rate")),
        str(sum(merges.values())),
        value(pool.get("largest_groups", [{}])[0].get("purity") if pool.get("largest_groups") else None, 2),
        str(pro.get("proposals", 0)),
        value(pro.get("precision")),
        value(pro.get("recall")),
        ",".join(f"{key}:{count}" for key, count in list(wrong.items())[:3]) or "-",
        value(outliers.get("precision_at_wrong")),
        f"{outliers.get('two_people_split_flagged', 0)}/{outliers.get('two_people_under_one_name', 0)}",
        f"{groups.get('groups_mostly_right', 0)}/{groups.get('suggested_groups', 0)}",
        value(result.get("import", {}).get("join_precision")),
        str(result.get("named_faces_moved_by_regroup", "?")),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("work", type=Path)
    parser.add_argument("--only", nargs="*", help="run only these scenarios")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20260101)
    parser.add_argument("--reuse", action="store_true", help="evaluate libraries already in WORK_DIR again")
    args = parser.parse_args()
    scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    names = args.only or list(scenarios)
    unknown = sorted(set(names) - set(scenarios))
    if unknown:
        raise SystemExit(f"Unknown scenarios: {', '.join(unknown)}")
    work = args.work.expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    results, failed = {}, []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {name: pool.submit(run_one, name, scenarios[name], work, args.seed, args.reuse) for name in names}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except subprocess.CalledProcessError:
                failed.append(name)
    header = [
        "scenario",
        "pool",
        "P",
        "R",
        "false",
        "merges",
        "top purity",
        "proposals",
        "prec",
        "recall",
        "wrong (top causes)",
        "outlier P@w",
        "split",
        "groups ok",
        "import P",
        "named moved",
    ]
    rows = [header] + [summary_row(name, results[name]) for name in names if name in results]
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)))
    (work / "summary.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if failed:
        print(f"Failed: {', '.join(failed)} (see {work}/<name>.log)", file=sys.stderr)
    moved = [name for name, result in results.items() if result.get("named_faces_moved_by_regroup")]
    if moved:
        print(f"Named faces changed person in: {', '.join(moved)}", file=sys.stderr)
    return 1 if failed or moved else 0


if __name__ == "__main__":
    sys.exit(main())
