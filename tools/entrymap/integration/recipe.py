"""Original tiny current-mirror integration recipe, with a synthetic scalar-W LUT.

This exercises Python sizing/export, not electrical validation. It does not use
or copy the local-only internet corpus, production LUTs, or simulator packages.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import xarray as xr

from apragma import SizingConstraint, size_circuit


NETLIST = """.subckt entrymap_mirror ibias tail vdd vss
.leaf_call nmos_biasgen_cs:bias ibias tail
.ends entrymap_mirror
"""


def synthetic_pdk():
    length = np.array([0.15e-6, 0.30e-6])
    vgs = np.linspace(0.0, 0.9, 16)
    vds = np.linspace(0.1, 1.7, 8)
    vsb = np.array([0.0])
    width = 1e-6
    lg, vg, vd, _ = np.meshgrid(length, vgs, vds, vsb, indexing="ij")
    factor = 1.5e-3 / (lg / 0.15e-6) * (1 + 0.05 * vd) * width
    axes = ["L", "VGS", "VDS", "VSB"]
    dataset = xr.Dataset({"ID": (axes, factor * vg**2), "GM": (axes, 2 * factor * vg)},
                         coords={"L": length, "VGS": vgs, "VDS": vds, "VSB": vsb, "W": width})
    dataset.attrs["device_type"] = "nmos"
    return {"n": dataset}


def numeric_fingerprint(run):
    digest = hashlib.sha256()
    shapes = {}
    for name, dataset in sorted(run.results.items()):
        shapes[name] = dict(dataset.sizes)
        digest.update(name.encode())
        for variable in sorted(dataset.variables):
            data = dataset[variable]
            digest.update(json.dumps([variable, list(data.dims), str(data.dtype)]).encode())
            values = np.asarray(data.values)
            if values.dtype.hasobject:
                digest.update(json.dumps(values.tolist(), sort_keys=True, default=str).encode())
            else:
                digest.update(np.ascontiguousarray(values).tobytes())
    return {"order": list(run.order), "shapes": shapes, "numeric_sha256": digest.hexdigest()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--library", required=True, type=Path)
    p.add_argument("--format", required=True, choices=("ngspice", "hspice", "spectre"))
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    constraints = (SizingConstraint().set_node("ibias", 1e-6, seed=True)
                   .set_param("bias:M1:m", 1).set_param("bias:M2:m", 8)
                   .set_netlist_format(args.format))
    run = size_circuit(NETLIST, constraints, pdk=synthetic_pdk(), lib_root=args.library)
    assert run.order == ("bias",) and not run.failures
    assert run.results and all(dataset.sizes for dataset in run.results.values())
    path = run.save_netlist(args.output)
    summary = {**numeric_fingerprint(run), "format": args.format, "netlist": path.name,
               "netlist_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (args.output / "sizing-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
