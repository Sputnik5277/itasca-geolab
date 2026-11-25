"""Pure-Python cycle-aware Sugiyama layered layout engine & true segment-crossing verifier (zero external binaries)."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Sequence


def find_back_edges(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Deterministic DFS back-edge detection (cycles only) to break loops into a DAG."""
    adj: dict[str, list[str]] = defaultdict(list)
    node_ids = [str(n["id"]) for n in nodes]
    for e in edges:
        u, v = str(e["src"]), str(e["dst"])
        if u in node_ids and v in node_ids:
            adj[u].append(v)

    indeg = {nid: 0 for nid in node_ids}
    for u, vs in adj.items():
        for v in vs:
            indeg[v] = indeg.get(v, 0) + 1
    roots = sorted([nid for nid in node_ids if indeg.get(nid, 0) == 0]) + sorted(node_ids)

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    back_edges: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def dfs(u: str) -> None:
        state[u] = 1
        for v in adj.get(u, []):
            st = state.get(v, 0)
            if st == 0:
                dfs(v)
            elif st == 1 and (u, v) not in seen_pairs:
                seen_pairs.add((u, v))
                back_edges.append((u, v))
        state[u] = 2

    for r in roots:
        if state.get(r, 0) == 0:
            dfs(r)
    return back_edges


def is_acyclic(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> bool:
    return len(find_back_edges(nodes, edges)) == 0


def assign_layers(nodes: list[dict[str, Any]], dag_edges: list[dict[str, Any]]) -> dict[str, int]:
    """Longest-path layering guaranteeing layer[dst] > layer[src] for every DAG edge."""
    node_ids = [str(n["id"]) for n in nodes]
    succs: dict[str, list[str]] = defaultdict(list)
    preds: dict[str, list[str]] = defaultdict(list)
    indeg = {nid: 0 for nid in node_ids}
    for e in dag_edges:
        u, v = str(e["src"]), str(e["dst"])
        if u == v:
            continue
        succs[u].append(v)
        preds[v].append(u)
        indeg[v] = indeg.get(v, 0) + 1

    queue = sorted([nid for nid in node_ids if indeg.get(nid, 0) == 0])
    topo: list[str] = []
    while queue:
        u = queue.pop(0)
        topo.append(u)
        for v in sorted(succs.get(u, [])):
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
        queue.sort()

    for nid in node_ids:
        if nid not in topo:
            topo.append(nid)

    layers: dict[str, int] = {nid: 0 for nid in node_ids}
    for u in topo:
        if preds.get(u):
            layers[u] = max(layers[p] + 1 for p in preds[u])
    return layers


def _expand_long_edges(
    node_ids: list[str],
    layers: dict[str, int],
    dag_edges: list[dict[str, Any]],
) -> tuple[dict[int, list[str]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    by_layer: dict[int, list[str]] = defaultdict(list)
    for nid in node_ids:
        by_layer[layers[nid]].append(nid)
    for lv in by_layer:
        by_layer[lv].sort()

    dummies: dict[str, dict[str, Any]] = {}
    seg_edges: list[dict[str, Any]] = []
    for idx, e in enumerate(dag_edges):
        u, v = str(e["src"]), str(e["dst"])
        if u == v:
            continue
        lu, lv = layers[u], layers[v]
        if lv - lu <= 1:
            seg_edges.append({"src": u, "dst": v, "orig_idx": idx})
            continue
        prev = u
        for step_idx, mid_l in enumerate(range(lu + 1, lv)):
            d_id = f"__dummy_{idx}_{step_idx}"
            dummies[d_id] = {"id": d_id, "layer": mid_l, "orig_idx": idx}
            by_layer[mid_l].append(d_id)
            seg_edges.append({"src": prev, "dst": d_id, "orig_idx": idx})
            prev = d_id
        seg_edges.append({"src": prev, "dst": v, "orig_idx": idx})
    return dict(by_layer), seg_edges, dummies


def count_crossings(order: dict[int, list[str]], edges: list[dict[str, Any]]) -> int:
    layer_levels = sorted(order.keys())
    pos_in_layer: dict[str, tuple[int, int]] = {}
    for lv in layer_levels:
        for i, nid in enumerate(order[lv]):
            pos_in_layer[nid] = (lv, i)

    crossings = 0
    for i in range(len(layer_levels) - 1):
        l1, l2 = layer_levels[i], layer_levels[i + 1]
        pair_edges: list[tuple[int, int]] = []
        for e in edges:
            u, v = str(e["src"]), str(e["dst"])
            if u in pos_in_layer and v in pos_in_layer:
                lu, pu = pos_in_layer[u]
                lv, pv = pos_in_layer[v]
                if lu == l1 and lv == l2:
                    pair_edges.append((pu, pv))
        for a in range(len(pair_edges)):
            u1, v1 = pair_edges[a]
            for b in range(a + 1, len(pair_edges)):
                u2, v2 = pair_edges[b]
                if (u1 < u2 and v1 > v2) or (u1 > u2 and v1 < v2):
                    crossings += 1
    return crossings


def _segments_cross(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    eps = 1e-6

    def _orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    # Bounding-box quick reject
    if max(p1[0], p2[0]) < min(q1[0], q2[0]) - eps or max(q1[0], q2[0]) < min(p1[0], p2[0]) - eps:
        return False
    if max(p1[1], p2[1]) < min(q1[1], q2[1]) - eps or max(q1[1], q2[1]) < min(p1[1], p2[1]) - eps:
        return False

    o1 = _orient(p1, p2, q1)
    o2 = _orient(p1, p2, q2)
    o3 = _orient(q1, q2, p1)
    o4 = _orient(q1, q2, p2)

    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (o3 > eps and o4 < -eps or o3 < -eps and o4 > eps):
        return True

    # Collinear positive-length overlap (ignoring single shared endpoint)
    if abs(o1) <= eps and abs(o2) <= eps and abs(o3) <= eps and abs(o4) <= eps:
        if abs(p1[0] - p2[0]) >= abs(p1[1] - p2[1]):
            a0, a1 = sorted((p1[0], p2[0]))
            b0, b1 = sorted((q1[0], q2[0]))
        else:
            a0, a1 = sorted((p1[1], p2[1]))
            b0, b1 = sorted((q1[1], q2[1]))
        return min(a1, b1) - max(a0, b0) > eps
    return False


def count_segment_crossings(polylines: Sequence[Sequence[tuple[float, float]]]) -> int:
    """Count geometric crossings and collinear overlaps across all edge polylines (forward + back-edges)."""
    segs: list[tuple[int, tuple[float, float], tuple[float, float]]] = []
    for poly_idx, poly in enumerate(polylines):
        for k in range(len(poly) - 1):
            a, b = poly[k], poly[k + 1]
            if abs(a[0] - b[0]) > 1e-7 or abs(a[1] - b[1]) > 1e-7:
                segs.append((poly_idx, a, b))
    crossings = 0
    for i in range(len(segs)):
        pi, a1, a2 = segs[i]
        for j in range(i + 1, len(segs)):
            pj, b1, b2 = segs[j]
            if pi == pj:
                continue
            if _segments_cross(a1, a2, b1, b2):
                crossings += 1
    return crossings


def barycenter_order(
    init_order: dict[int, list[str]],
    edges: list[dict[str, Any]],
    *,
    sweeps: int = 24,
) -> dict[int, list[str]]:
    levels = sorted(init_order.keys())
    order = {lv: list(items) for lv, items in init_order.items()}
    up_nbrs: dict[str, list[str]] = defaultdict(list)
    dn_nbrs: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        u, v = str(e["src"]), str(e["dst"])
        dn_nbrs[u].append(v)
        up_nbrs[v].append(u)

    def _sort_layer(lv: int, ref_lv: int, nbr_map: dict[str, list[str]]) -> None:
        ref_pos = {nid: idx for idx, nid in enumerate(order[ref_lv])}
        cur_pos = {nid: idx for idx, nid in enumerate(order[lv])}

        def key_fn(nid: str) -> tuple[float, int, str]:
            nbrs = [ref_pos[nb] for nb in nbr_map.get(nid, []) if nb in ref_pos]
            if not nbrs:
                return (float(cur_pos[nid]), cur_pos[nid], nid)
            return (sum(nbrs) / len(nbrs), cur_pos[nid], nid)

        order[lv] = sorted(order[lv], key=key_fn)

    best_order = {lv: list(items) for lv, items in order.items()}
    best_cross = count_crossings(best_order, edges)
    if best_cross == 0 or len(levels) < 2:
        return best_order

    for _ in range(sweeps):
        for i in range(1, len(levels)):
            _sort_layer(levels[i], levels[i - 1], up_nbrs)
        for i in range(len(levels) - 2, -1, -1):
            _sort_layer(levels[i], levels[i + 1], dn_nbrs)
        cur_cross = count_crossings(order, edges)
        if cur_cross < best_cross:
            best_cross = cur_cross
            best_order = {lv: list(items) for lv, items in order.items()}
            if best_cross == 0:
                break
    return best_order


def detect_overlaps(boxes: list[tuple[str, float, float, float, float]]) -> list[tuple[str, str]]:
    """Detect AABB overlapping pairs among (id, x0, y0, x1, y1) rectangles."""
    overlaps: list[tuple[str, str]] = []
    for i in range(len(boxes)):
        id1, ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            id2, bx0, by0, bx1, by1 = boxes[j]
            if ax0 < bx1 and ax1 > bx0 and ay0 < by1 and ay1 > by0:
                overlaps.append((id1, id2))
    return overlaps


def layout_roadmap(
    ir: dict[str, Any],
    node_sizes: dict[str, tuple[float, float]],
    *,
    h_gap: float = 1.0,
    v_gap: float = 1.05,
    lane_gap: float = 1.15,
    sweeps: int = 24,
) -> dict[str, Any]:
    """Compute deterministic top-to-bottom coordinates and nested non-crossing right-side orthogonal lanes."""
    nodes = ir.get("nodes") or []
    edges = ir.get("edges") or []
    node_ids = sorted(str(n["id"]) for n in nodes)

    raw_back = find_back_edges(nodes, edges)
    back_set = set(raw_back)
    dag_edges: list[dict[str, Any]] = []
    back_edge_objs: list[dict[str, Any]] = []
    forward_edge_objs: list[dict[str, Any]] = []

    for idx, e in enumerate(edges):
        src, dst = str(e["src"]), str(e["dst"])
        if (src, dst) in back_set:
            back_edge_objs.append({**e, "idx": idx})
            dag_edges.append({"src": dst, "dst": src, "orig_idx": idx})
        else:
            forward_edge_objs.append({**e, "idx": idx})
            dag_edges.append({"src": src, "dst": dst, "orig_idx": idx})

    layers = assign_layers(nodes, dag_edges)
    init_order, seg_edges, dummies = _expand_long_edges(node_ids, layers, dag_edges)
    order = barycenter_order(init_order, seg_edges, sweeps=sweeps)
    crossings = count_crossings(order, seg_edges)

    def _size(nid: str) -> tuple[float, float]:
        if nid in dummies:
            return (0.0, 0.2)
        return node_sizes.get(nid, (3.2, 1.0))

    levels = sorted(order.keys())
    layer_widths: dict[int, float] = {}
    layer_heights: dict[int, float] = {}
    for lv in levels:
        items = [nid for nid in order[lv] if nid not in dummies]
        ws = [_size(nid)[0] for nid in items]
        hs = [_size(nid)[1] for nid in items]
        layer_widths[lv] = sum(ws) + h_gap * max(0, len(items) - 1)
        layer_heights[lv] = max(hs) if hs else 1.0

    y_centers: dict[int, float] = {}
    cur_y = 0.0
    for i, lv in enumerate(levels):
        h = layer_heights[lv]
        if i == 0:
            y_centers[lv] = 0.0
            cur_y = -h / 2.0
        else:
            cur_y -= v_gap + h / 2.0
            y_centers[lv] = cur_y
            cur_y -= h / 2.0

    positions: dict[str, tuple[float, float]] = {}
    boxes: list[tuple[str, float, float, float, float]] = []
    max_right = 0.0
    min_left = 0.0
    for lv in levels:
        real_items = [nid for nid in order[lv] if nid not in dummies]
        tot_w = layer_widths[lv]
        x_cursor = -tot_w / 2.0
        yc = y_centers[lv]
        for nid in real_items:
            w, h = _size(nid)
            xc = x_cursor + w / 2.0
            positions[nid] = (round(xc, 4), round(yc, 4))
            boxes.append((nid, xc - w / 2.0, yc - h / 2.0, xc + w / 2.0, yc + h / 2.0))
            max_right = max(max_right, xc + w / 2.0)
            min_left = min(min_left, xc - w / 2.0)
            x_cursor += w + h_gap
        for nid in order[lv]:
            if nid in dummies:
                positions[nid] = (round(max_right + 0.5, 4), round(yc, 4))

    # Sort back-edges by span ascending -> shortest span gets inner lane (lane_idx=0), longest span gets outer lane (0 crossings!)
    back_routes: list[dict[str, Any]] = []
    back_sorted = sorted(
        back_edge_objs,
        key=lambda b: (
            abs(layers.get(str(b["src"]), 0) - layers.get(str(b["dst"]), 0)),
            -layers.get(str(b["dst"]), 0),
            layers.get(str(b["src"]), 0),
            str(b["src"]),
            str(b["dst"]),
        ),
    )
    for lane_idx, be in enumerate(back_sorted):
        lane_x = round(max_right + lane_gap * (lane_idx + 1) + 0.85, 4)
        back_routes.append({**be, "lane_x": lane_x, "lane_idx": lane_idx})

    return {
        "layers": layers,
        "order": order,
        "positions": positions,
        "dummies": dummies,
        "seg_edges": seg_edges,
        "forward_edges": forward_edge_objs,
        "back_edges": back_routes,
        "crossings": crossings,
        "boxes": boxes,
        "min_left": min_left,
        "max_right": max_right,
        "y_centers": y_centers,
        "layer_heights": layer_heights,
    }
