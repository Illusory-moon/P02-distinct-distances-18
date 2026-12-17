"""Verify a JSON lattice construction independently of the search engine."""

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path
from time import perf_counter


def read_points(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    n = data.get("grid_size")
    if type(n) is not int or n < 1:
        raise ValueError("grid_size must be a positive integer")
    raw_points = data.get("points")
    if not isinstance(raw_points, list):
        raise ValueError("points must be a list")
    points = []
    for point in raw_points:
        if (
            not isinstance(point, list)
            or len(point) != 2
            or any(type(c) is not int or not 0 <= c < n for c in point)
        ):
            raise ValueError(f"invalid point in {n}x{n} grid: {point!r}")
        points.append(tuple(point))
    if len(set(points)) != len(points):
        raise ValueError("duplicate point")
    if "max_size" in data and (
        type(data["max_size"]) is not int or data["max_size"] != len(points)
    ):
        raise ValueError("max_size does not match the number of points")
    return n, points


def pair_distances(points):
    return {
        (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
        for a, b in combinations(points, 2)
    }


def displacement_distances(n, points):
    # One orientation per nonzero displacement. Count occupied translations
    # of that displacement, then combine the counts on each distance shell.
    occupied = set(points)
    shells = {}
    for dx in range(n):
        for dy in range(1 - n if dx else 1, n):
            count = sum((x + dx, y + dy) in occupied for x, y in occupied)
            if count:
                distance = dx * dx + dy * dy
                shells[distance] = shells.get(distance, 0) + count
    return sum(shells.values()), set(shells)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("construction", type=Path)
    parser.add_argument("--cross-check", action="store_true")
    args = parser.parse_args()
    started = perf_counter()
    try:
        n, points = read_points(args.construction)
        distances = pair_distances(points)
        pairs = len(points) * (len(points) - 1) // 2
        print(f"grid={n}x{n} points={len(points)} pairs={pairs} "
              f"distinct_squared_distances={len(distances)}")
        if args.cross_check:
            counted_pairs, shells = displacement_distances(n, points)
            print(f"cross_check=displacements pairs={counted_pairs} "
                  f"distinct_squared_distances={len(shells)}")
            if counted_pairs != pairs or shells != distances:
                raise ValueError("distance methods disagree")
        if len(distances) != pairs:
            raise ValueError("repeated squared distance")
    except (OSError, ValueError) as error:
        print(f"FAIL {error} elapsed_seconds={perf_counter() - started:.6f}")
        return 1
    print(f"PASS elapsed_seconds={perf_counter() - started:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
