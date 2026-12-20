"""Recheck the released measurements and reproduce the statistics in Tables 4.1–4.5."""
import argparse
import csv
import json
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "Motion_Lab" / "app"
sys.path.insert(0, str(APP))
from position import Filter

ROUTES = ("E1", "E2", "E3", "E4")
STATES = ("INIT", "UPDATED", "NO_UPDATE", "WAIT_FIXED", "REJECTED", "RESET")
LABELS = ("Horizontal RMS", "Vertical RMS", "3D RMS", "Median 3D", "P95 3D", "Maximum 3D")


def load_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def enu(row, prefix=""):
    return np.array([float(row[prefix + axis + "_m"]) for axis in ("east", "north", "up")])


def require(ok, message):
    if not ok:
        raise ValueError(message)


def interpolate(pair, second):
    """Offsets are in ns relative to this observation. No extrapolation."""
    left, right = pair
    require(all(int(r["elapsed_s"]) == second for r in pair), "Reference epoch mismatch")
    a, b = int(left["offset_ns"]), int(right["offset_ns"])
    require(a <= 0 <= b and 0 < b-a <= 150_000_000, "Invalid reference bracket")
    return enu(left) + (enu(right) - enu(left)) * (-a / (b-a))


def verify(route):
    observations = load_csv(HERE / route / "epochs.csv")
    support = load_csv(HERE / route / "reference.csv")
    require(len(support) == 2 * len(observations) > 0, route + " has missing data")
    kf = Filter(static=False)
    samples = []
    for i, row in enumerate(observations):
        key = f"{route} at {i} s"
        require(int(row["elapsed_s"]) == i, key + " time gap")
        raw = enu(row, "raw_")
        ref = interpolate(support[2*i:2*i+2], i)
        require(np.max(np.abs(enu(row, "reference_")-ref)) < 1e-7, key + " reference")
        ha, va = float(row["hacc_m"]), float(row["vacc_m"])
        fix = row["solution"]
        require(fix in {"FIXED", "FLOAT", "DGNSS"}, key + " solution type")
        estimate, state = kf.update(i*1000, raw, fix, ha, va)
        valid = estimate is not None
        require(state == row["filter_status"] and int(row["pos_valid"]) == valid, key + " KF status")
        # Stored positions passed through ECEF output rounding before rotation into ENU.
        stored = enu(row, "filtered_") if valid else None
        if valid:
            require(np.linalg.norm(stored-estimate) <= 1e-5, key + " KF position")
        else:
            require(not any(row["filtered_"+ax+"_m"] for ax in ("east", "north", "up")), key)
        velocity = [float(row["v"+ax+"_mps"]) for ax in "xyz"]
        require(int(row["vel_valid"]) == 1 and np.isfinite(velocity).all(), key + " velocity")
        samples.append(dict(t=i*1000, raw=raw.tolist(), ref=ref.tolist(), vxyz=velocity,
                            pos=None if stored is None else stored.tolist(), kf=state, mode=fix,
                            speed=float(row["ground_speed_mps"]), ha=ha, sa=float(row["sacc_mps"]),
                            delta=None if stored is None else float(np.linalg.norm((stored-raw)[:2])),
                            n=i+1, gaps=0, interval=1000, num_sv=int(row["satellites"])))
    return samples


def stats(residual):
    rms = lambda x: float(np.sqrt(np.mean(x*x)))
    horizontal = np.linalg.norm(residual[:, :2], axis=1)
    vertical = residual[:, 2]
    distance = np.linalg.norm(residual, axis=1)
    return np.array([rms(horizontal), rms(vertical), rms(distance), np.median(distance),
                     np.percentile(distance, 95), distance.max()])


def calculate(trials):
    tables = {name: [] for name in ("position", "peaks", "filter", "availability", "gaps")}
    for key, points in trials.items():
        count = len(points)
        mode = Counter(p["mode"] for p in points)
        states = Counter(p["kf"] for p in points)
        use = np.array([p["pos"] is not None for p in points])
        n = int(use.sum())
        residual = np.array([np.subtract(p["raw"], p["ref"]) for p in points])
        h, v, d, median, p95, peak = stats(residual)
        j = int(np.argmax(np.linalg.norm(residual, axis=1)))
        tables["position"].append(dict(route=key, epochs=count, horizontal_rms_m=h,
            vertical_rms_m=v, rms_3d_m=d, mean_up_m=residual[:, 2].mean()))
        tables["peaks"].append(dict(route=key, median_m=median, p95_m=p95, maximum_m=peak,
            peak_elapsed_s=j, horizontal_at_peak_m=np.linalg.norm(residual[j,:2]),
            up_at_peak_m=residual[j,2]))
        if n:
            before = stats(residual[use])
            after = stats(np.array([np.subtract(p["pos"], p["ref"]) for p in points
                                    if p["pos"] is not None]))
            for metric, a, b in zip(LABELS, before, after):
                tables["filter"].append(dict(route=key, matched=n, metric=metric,
                    receiver_m=a, filtered_m=b, reduction_mm=(a-b)*1000, reduction_pct=100*(a-b)/a))
        tables["availability"].append(dict(route=key, epochs=count, fixed=mode["FIXED"],
            float_epochs=mode["FLOAT"], dgnss=mode["DGNSS"], fixed_pct=100*mode["FIXED"]/count,
            complete=n, complete_pct=100*n/count))
        longest = max((len(list(g)) for ok,g in groupby(use) if not ok), default=0)
        tables["gaps"].append(dict(route=key, **{s:states[s] for s in STATES}, longest_gap_epochs=longest))
        print(f"{key}   3D RMS {d:7.3f} m    complete {n:3}/{count}    longest gap {longest:3}")
    return tables


def check_table(name, rows, export):
    path = HERE / "tables" / (name + ".csv")
    if export:
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: f"{x:.7f}" if isinstance(x, float) else x for k,x in row.items()})
    else:
        for actual, expected in zip(rows, load_csv(path), strict=True):
            require(actual.keys() == expected.keys(), path.name + " columns")
            for k, value in actual.items():
                ok = (abs(float(expected[k])-value) < 1e-6 if isinstance(value, float)
                      else str(value) == expected[k])
                require(ok, f"{name} / {actual['route']} / {k}")


def replay(trials):
    html = (APP / "dashboard.html").read_text(encoding="utf-8")
    marker = "/*REPLAY*/null"
    require(html.count(marker) == 1, "Dashboard template changed")
    html = html.replace(marker, json.dumps(trials, allow_nan=False, separators=(",", ":")))
    html = html.replace('<link rel="stylesheet" href="/live.css">', "")
    html = html.replace('<script src="/live.js"></script>', "")
    dest = HERE / "local" / "replay.html"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(html, encoding="utf-8")
    print("Open Experiments/local/replay.html in a browser.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true", help="Build an offline dashboard")
    parser.add_argument("--export", action="store_true", help="Replace the five summary tables")
    args = parser.parse_args()
    trials = {route:verify(route) for route in ROUTES}
    for name, rows in calculate(trials).items():
        check_table(name, rows, args.export)
    print("Reference interpolation, dynamic filter and five tables verified." if not args.export
          else "Rebuilt five tables.")
    if args.replay:
        replay(trials)
