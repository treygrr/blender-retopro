"""Topology checks on plain triangle arrays (numpy only, no bmesh)."""
import numpy as np


def _components(nv, a, b):
    """Label connected vertices by min-label hooking with pointer jumping."""
    lab = np.arange(nv, dtype=np.int64)
    while True:
        la, lb = lab[a], lab[b]
        m = la != lb
        if not m.any():
            return lab
        lo, hi = np.minimum(la[m], lb[m]), np.maximum(la[m], lb[m])
        np.minimum.at(lab, hi, lo)
        while True:                          # compress
            nxt = lab[lab]
            if np.array_equal(nxt, lab):
                break
            lab = nxt
        a, b = a[m], b[m]


def analyse(co, tris):
    nv = len(co)
    t = tris.astype(np.int64)
    degenerate = (t[:, 0] == t[:, 1]) | (t[:, 1] == t[:, 2]) | (t[:, 2] == t[:, 0])
    e1, e2 = co[t[:, 1]] - co[t[:, 0]], co[t[:, 2]] - co[t[:, 0]]
    area = np.linalg.norm(np.cross(e1.astype(np.float64), e2), axis=1) * .5
    he = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    lo, hi = he.min(1), he.max(1)
    key = lo * nv + hi
    order = np.argsort(key, kind="stable")
    k = key[order]
    first = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    count = np.diff(np.r_[first, len(k)])
    direction = np.where(he[:, 0] < he[:, 1], 1, -1)[order]
    balance = np.add.reduceat(direction, first)
    ulo, uhi = lo[order][first], hi[order][first]
    lab = _components(nv, ulo, uhi)
    used = np.zeros(nv, bool); used[t.ravel()] = True
    return {"verts": nv, "tris": len(t), "boundary_edges": int((count == 1).sum()),
            "nonmanifold_edges": int((count > 2).sum()),
            "flipped_edges": int(((count == 2) & (balance != 0)).sum()),
            "islands": int(len(np.unique(lab[used]))), "loose_verts": int((~used).sum()),
            "degenerate_tris": int((degenerate | (area == 0)).sum()), "area": float(area.sum())}
