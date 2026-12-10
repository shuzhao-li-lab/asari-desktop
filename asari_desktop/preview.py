"""Builds the result dashboard data.

Port of all-in-one-staging/app/utils/asari/preview_utils.py, updated for the
asari 2.x output layout (Feature_table.tsv at the project root, and
cmap.pickle only with --diagnosis True).
"""

import json
import os
import pickle

import numpy as np
import pandas as pd

META_COLUMNS = [
    "id_number", "mz", "rtime", "rtime_left_base", "rtime_right_base",
    "parent_masstrack_id", "peak_area", "cSelectivity", "goodness_fitting",
    "snr", "detection_counts", "RI",
]
MAX_POINTS = 50_000          # features sent to the browser for scatter plots
MAX_RT_POINTS = 400          # points per sample in the RT alignment plot


def _r(values, digits):
    return [None if not np.isfinite(v) else round(float(v), digits) for v in values]


def build_preview(project_dir: str) -> dict:
    table = os.path.join(project_dir, "Feature_table.tsv")
    header = pd.read_csv(table, sep="\t", nrows=0).columns.tolist()
    meta = [c for c in header if c in META_COLUMNS]
    samples = [c for c in header if c not in META_COLUMNS]
    df = pd.read_csv(table, sep="\t", usecols=meta)

    n_features = len(df)
    sampled = df
    if n_features > MAX_POINTS:
        idx = np.sort(np.random.default_rng(0).choice(n_features, MAX_POINTS, replace=False))
        sampled = df.iloc[idx]

    description = (
        f"Project retrieved <strong>{n_features:,}</strong> features from "
        f"<strong>{len(samples)}</strong> samples. This dashboard shows all features of "
        "varying measurement quality; filter by snr, peak shape and cSelectivity for analysis."
    )
    if len(sampled) < n_features:
        description += f"<br>Plots show a random subset of {MAX_POINTS:,} features."

    preview = {
        "description": description,
        "n_features": n_features,
        "samples": samples,
        "id": sampled["id_number"].astype(str).tolist(),
        "mz": _r(sampled["mz"], 4),
        "rtime": _r(sampled["rtime"], 2),
        "peak_area_sqrt": _r(np.sqrt(sampled["peak_area"].clip(lower=0)), 1),
        "log10_snr": _r(np.log10(sampled["snr"].clip(lower=0) + 1), 3),
        "peak_shape": _r(sampled["goodness_fitting"], 3),
        "c_selectivity": _r(sampled["cSelectivity"], 3),
        "detection_counts": sampled["detection_counts"].astype(int).tolist(),
        "rt_align": None,
    }

    cmap_path = os.path.join(project_dir, "cmap.pickle")
    if os.path.exists(cmap_path):
        with open(cmap_path, "rb") as f:
            preview["rt_align"] = rt_alignment(pickle.load(f))
    return preview


def rt_alignment(cmap: dict) -> list:
    """Per sample: retention-time shift applied by asari, along the RT axis."""
    scan_rt = cmap["dict_scan_rtime"]
    rt_length = cmap["rt_length"]
    step = max(1, rt_length // MAX_RT_POINTS)
    scans = range(0, rt_length, step)
    out = []
    for rec in cmap["rt_records"]:
        d = rec.get("reverse_rt_cal_dict") or {}
        out.append({
            "name": rec["name"],
            "rtime": [round(scan_rt[k], 2) for k in scans],
            "shift": [round(scan_rt[d.get(k, k)] - scan_rt[k], 3) for k in scans],
        })
    return out


def write_preview(project_dir: str, out_path: str) -> dict:
    preview = build_preview(project_dir)
    with open(out_path, "w") as f:
        json.dump(preview, f)
    return preview
