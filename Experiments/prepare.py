"""Private-input stage of the Single/Dynamic route comparison. See README for formats."""
import csv
from datetime import datetime
import json
from pathlib import Path

import numpy as np

from compare import HERE, load_csv, require
from position import rotation, stamp
from record import audit


def reference_samples(lla_file, odometry_file):
    """Check the source clocks before converting supplied LLA to WGS 84 ECEF."""
    samples = load_csv(lla_file)
    odometry = load_csv(odometry_file)
    for measurement, pose in zip(samples, odometry, strict=True):
        require(measurement["odom_seq"] == pose["field.header.seq"], "Sequence mismatch")
        require(measurement["unix_ns"] == measurement["odom_stamp_ns"] ==
                pose["field.header.stamp"], "Odometry time mismatch")
        sec, frac = measurement["utc_iso"].removesuffix("Z").split(".")
        utc = int(datetime.fromisoformat(sec + "+00:00").timestamp())
        require(utc * 10**9 + int(frac.ljust(9, "0")) == int(measurement["unix_ns"]),
                "UTC timestamp mismatch")
    ns = np.array([int(r["unix_ns"]) for r in samples], dtype=np.int64)
    require(len(ns) >= 2 and np.all(np.diff(ns) > 0), "Invalid reference times")
    lat, lon, height = np.array([[float(r[k]) for k in ("lat_deg", "lon_deg", "height_m")]
                                 for r in samples]).T
    phi, lam = np.radians(lat), np.radians(lon)
    e2 = 6.6943799901413165e-3
    radius = 6378137.0 / np.sqrt(1 - e2 * np.sin(phi)**2)
    r = (radius + height) * np.cos(phi)
    xyz = np.column_stack([r*np.cos(lam), r*np.sin(lam),
                           ((1-e2)*radius + height)*np.sin(phi)])
    require(np.isfinite(xyz).all(), "Invalid reference position")
    return ns, xyz


def prepare(session, lla, odometry, gps_utc):
    files = list(session.glob("*_A.ubx"))
    require(len(files) == 1 and not list(session.glob("*_B.ubx")), "Expected one Single run")
    source = files[0]
    require(audit(source)["aligned"], "UBX and CSV disagree")
    records = load_csv(source.with_suffix(".csv"))
    ns, xyz = reference_samples(lla, odometry)
    start = stamp(records[0])
    rows, support = [], []
    with (session / "epochs.jsonl").open(encoding="utf-8") as f:
        for i, (row, line) in enumerate(zip(records, f, strict=True)):
            item = json.loads(line)["receivers"]["A"]
            t = stamp(row)
            require(t == item["t"] == start + 1000*i, "Expected consecutive 1 Hz observations")
            require(row["profile"] == "Dynamic" and row["mode"] == item["mode"] and
                    row["kf_status"] == item["kf"], "Inconsistent state")
            require(item["vel_valid"] and item["raw_valid"], "Invalid receiver input")
            require(bool(int(row["pos_valid"])) == (item["xyz"] is not None), "Validity mismatch")
            for name, fields in (("rawxyz", ["raw_"+a+"_m" for a in "xyz"]),
                                 ("vxyz", ["v"+a+"_mps" for a in "xyz"]),
                                 ("xyz", [a+"_m" for a in "xyz"])):
                if item[name] is not None:
                    require([float(row[k]) for k in fields] == item[name], name+" mismatch")
            if i == 0:
                origin = np.array(item["rawxyz"])
                transform = rotation(origin)

            def project(point):
                return transform @ (np.asarray(point) - origin)

            now = (t + 315964800000 - gps_utc*1000)*1000000
            hi = max(1, int(ns.searchsorted(now)))
            lo = hi - 1
            require(hi < len(ns) and ns[lo] <= now <= ns[hi] and ns[hi]-ns[lo] <= 150000000,
                    "Reference bracket missing or too wide")
            ref = xyz[lo] + (xyz[hi]-xyz[lo])*((now-ns[lo])/(ns[hi]-ns[lo]))
            record = dict(elapsed_s=i, solution=item["mode"], filter_status=item["kf"],
                          pos_valid=int(item["xyz"] is not None), vel_valid=1,
                          hacc_m=item["ha"], vacc_m=item["v_acc_m"], sacc_mps=item["sa"],
                          satellites=int(item["num_sv"]))
            record.update(zip(("vx_mps", "vy_mps", "vz_mps"), item["vxyz"]))
            record["ground_speed_mps"] = item["speed"]
            for label, value in (("raw", item["rawxyz"]), ("filtered", item["xyz"]), ("reference", ref)):
                values = [""]*3 if value is None else np.round(project(value), 9)
                for axis, v in zip(("east", "north", "up"), values):
                    record[f"{label}_{axis}_m"] = v
            rows.append(record)
            for j in (lo, hi):
                point = dict(elapsed_s=i, offset_ns=int(ns[j]-now))
                point.update(zip(("east_m","north_m","up_m"), np.round(project(xyz[j]), 9)))
                support.append(point)
    return rows, support


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("session", "lla", "odometry"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--gps-utc", type=int, required=True, help="GPS minus UTC in seconds")
    args = parser.parse_args()
    result = prepare(args.session, args.lla, args.odometry, args.gps_utc)
    from tempfile import mkdtemp
    root = HERE / "local"
    root.mkdir(exist_ok=True)
    dest = Path(mkdtemp(dir=root, prefix="route_"))
    for filename, data in zip(("epochs.csv", "reference.csv"), result):
        with (dest / filename).open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    print("Saved local tables in", dest.relative_to(HERE))
