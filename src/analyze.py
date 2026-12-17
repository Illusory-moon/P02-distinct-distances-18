"""Audit saved round-01 data and model the cost of a 15-point exhaustion."""

import argparse
import csv
import gzip
import json
from collections import Counter
from itertools import combinations, product
from math import comb, exp
from pathlib import Path

from search import construction, save, verify


def distance_collision_rates(n):
    points = list(product(range(n), repeat=2))
    by_point = [Counter() for _ in points]
    by_distance = Counter()
    for i, j in combinations(range(len(points)), 2):
        x, y = points[i]
        u, v = points[j]
        distance = (x - u) ** 2 + (y - v) ** 2
        by_distance[distance] += 1
        by_point[i][distance] += 1
        by_point[j][distance] += 1
    shared = sum(comb(count, 2) for bins in by_point for count in bins.values())
    disjoint = sum(comb(count, 2) for count in by_distance.values()) - shared
    return {
        "distance_count": len(by_distance),
        "shared_collisions": shared,
        "disjoint_collisions": disjoint,
        "p_shared": shared / (len(points) * comb(len(points) - 1, 2)),
        "p_disjoint": disjoint / (3 * comb(len(points), 4)),
    }


def model(n, target, multiplier, rates):
    def conflict_mean(k):
        return 3 * multiplier * (
            comb(k, 3) * rates["p_shared"] + comb(k, 4) * rates["p_disjoint"]
        )

    estimate_by_depth = [float((n + 1) // 2)]
    for d in range(2, target + 1):
        mean = conflict_mean(d)
        eligible = exp(conflict_mean(d - 1) - mean)
        need = target - d
        estimated = 0
        for root in range((n + 1) // 2):
            pool = n * n - 1 - root
            passed_order_cut = 0.0
            for m in range(need, pool - d + 2):
                # Approximate the number of additional points compatible with
                # the parent by a binomial, then place them in a uniform order.
                probability = (
                    comb(pool - d + 1, m) * eligible**m
                    * (1 - eligible)**(pool - d + 1 - m)
                )
                order_cut = comb(m + d - 1 - need, d - 1) / comb(m + d - 1, d - 1)
                passed_order_cut += probability * order_cut
            estimated += comb(pool, d - 1) * exp(-mean) * passed_order_cut
        estimate_by_depth.append(estimated)
    return estimate_by_depth


def cost_estimate(rates, regression, aggregate_rate, single_rate):
    cases = []
    for multiplier in (1.15, 1.0, 0.85):
        depths = model(18, 15, multiplier, rates)
        nodes = sum(depths)
        cases.append({
            "collision_mean_multiplier": multiplier, "estimated_nodes": nodes,
            "estimated_nodes_by_depth": depths,
            "parallel_days": nodes / aggregate_rate / 86400,
            "single_worker_days": nodes / single_rate / 86400,
        })
    predicted_9 = sum(model(9, 9, 1.0, distance_collision_rates(9)))
    return {
        "label": "HEURISTIC", "target": 15, "target_pairs": comb(15, 2),
        "target_search_executed": False, "grid_collision_rates": rates,
        "aggregate_nodes_per_second": aggregate_rate,
        "single_worker_nodes_per_second": single_rate,
        "scenarios": cases,
        "regression_check": {
            "predicted_9x9_nodes": predicted_9,
            "observed_9x9_nodes": regression["branch_9"]["work"],
            "predicted_over_observed": predicted_9 / regression["branch_9"]["work"],
        },
    }


def greedy_statistics(out, result, events):
    histogram = Counter()
    for worker, end in result["workers"].items():
        if end["mode"] != "greedy":
            continue
        sizes = gzip.decompress((out / f"{worker}.bin.gz").read_bytes())
        counts = Counter(sizes)
        if len(sizes) != end["work"] or counts != Counter(dict(enumerate(end["histogram"]))):
            raise ValueError(f"greedy log mismatch for {worker}")
        best = 0
        for index, size in enumerate(sizes, start=1):
            if size > best:
                best = size
                event = events[worker, index]
                if event["best"] != best:
                    raise ValueError(f"greedy best event mismatch for {worker} at {index}")
        histogram.update(counts)
    curve = []
    best = 0
    for event in sorted(events.values(), key=lambda event: event["seconds"]):
        if event["best"] > best:
            best = event["best"]
            curve.append({k: event[k] for k in ("seconds", "best", "worker", "work")})
    duration = max(end["seconds"] for end in result["workers"].values() if end["mode"] == "greedy")
    curve.append({"seconds": duration, "best": best, "worker": "", "work": ""})
    with (out / "greedy_curve.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=("seconds", "best", "worker", "work"))
        writer.writeheader()
        writer.writerows(curve)
    return histogram, curve


def plot_greedy(out, curve, stop_time, target):
    width, height = 760, 370
    left, right, top, bottom = 78, 728, 85, 290
    x_end = max(curve[-1]["seconds"], stop_time)
    visible_minimum = min(9, min(p["best"] for p in curve) - 1)
    y_floor = min(target - 1, visible_minimum)

    def x(sec):
        return left + (right - left) * sec / x_end

    def y(count):
        return bottom - (bottom - top) * (count - y_floor) / (target - y_floor + 0.35)

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">18×18 greedy restarts</title>',
        '<desc id="description">Running best over the elapsed clocks of the greedy workers.</desc>',
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#203249">',
        '<text x="78" y="34" font-size="22" font-weight="bold">18×18 greedy restarts</text>',
        '<text x="78" y="58" font-size="13">Best found by any greedy worker at its own elapsed time</text>',
        f'<path d="M {left} {top} V {bottom} H {right}" fill="none" stroke="#526378"/>',
    ]
    for i in range(6):
        seconds = x_end * i / 5
        svg.append(f'<text x="{x(seconds):.2f}" y="314" text-anchor="middle" '
                   f'font-size="12">{seconds:.2f}</text>')
    for tick in range(y_floor, target + 1):
        line_y = y(tick)
        color = "#be7434" if tick == target else "#dce5ee"
        svg.append(f'<path d="M {left} {line_y:.2f} H {right}" stroke="{color}" stroke-dasharray="4 4"/>')
        svg.append(f'<text x="65" y="{line_y + 4:.2f}" text-anchor="end" '
                   f'font-size="12">{tick}</text>')
    first = curve[0]
    path = f'M {x(first["seconds"]):.2f} {y(first["best"]):.2f}'
    for point in curve[1:]:
        path += f' H {x(point["seconds"]):.2f} V {y(point["best"]):.2f}'
    svg.append(f'<path d="{path}" fill="none" stroke="#007991" stroke-width="3"/>')
    for point in curve[:-1]:
        svg.append(f'<circle cx="{x(point["seconds"]):.2f}" cy="{y(point["best"]):.2f}" '
                   'r="4" fill="#007991"/>')
    svg.extend([
        '<text x="405" y="345" text-anchor="middle" font-size="14">Worker elapsed time (seconds)</text>',
        '<text transform="translate(22 188) rotate(-90)" text-anchor="middle" font-size="14">'
        'Construction size</text>',
        '</g></svg>',
    ])
    (out / "greedy_curve.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "out")
    out = parser.parse_args().out
    result = json.loads((out / "sprint_18x18.json").read_text(encoding="utf-8"))
    regression = json.loads((out / "regression_9x9.json").read_text(encoding="utf-8"))
    events = [json.loads(line) for line in
              (out / "sprint_18x18.jsonl").read_text(encoding="utf-8").splitlines()]
    winner = result["winner"]
    if winner is None:
        raise ValueError("analysis requires the round-01 winning run")
    greedy_events = {(e["worker"], e["work"]): e for e in events
                     if e["mode"] == "greedy" and e["kind"] in {"best", "found"}}
    histogram, curve = greedy_statistics(out, result, greedy_events)
    greedy_best = result["best_by_mode"]["greedy"]
    greedy_path = out / "18x18_greedy_best.json"
    save(greedy_path, construction(18, greedy_best["worker"], greedy_best["points"]))
    greedy_check = verify(greedy_path)
    if greedy_check["exit_code"] != 0:
        raise ValueError(greedy_check["output"])
    branch = [e for e in result["workers"].values() if e["mode"] == "branch"]
    depth_nodes = [sum(depths) for depths in zip(*(e["depth_nodes"] for e in branch))]
    branch_nodes = result["work_totals"]["branch"]
    assert sum(depth_nodes) == branch_nodes
    assert sum(histogram.values()) == result["work_totals"]["greedy"]
    rates = distance_collision_rates(18)
    assert rates["distance_count"] == result["distance_count"]
    plot_greedy(out, curve, winner["seconds"], result["target"])
    save(out / "analysis_18x18.json", {
        "greedy_histogram": dict(sorted(histogram.items())),
        "greedy_restarts_per_minute_using_wall_seconds":
            60 * sum(histogram.values()) / result["wall_seconds"],
        "greedy_best_verification": greedy_check,
        "branch_depth_nodes": depth_nodes,
        "branch_size_prunes": sum(e["size_prunes"] for e in branch),
        "branch_distance_prunes": sum(e["distance_prunes"] for e in branch),
        "branch_roots_exhausted": sum(e["roots_done"] for e in branch),
        "winner_milestones": [{k: e[k] for k in ("seconds", "work", "best")}
                              for e in events if e["worker"] == winner["worker"]
                              and e["kind"] in {"best", "found"}],
        "estimate": cost_estimate(
            rates, regression, branch_nodes / result["wall_seconds"],
            winner["work"] / winner["seconds"],
        ),
    })
    print(f"PASS restart traces, {greedy_best['best']}-point greedy construction, "
          "branch totals, distance universe")


if __name__ == "__main__":
    main()
