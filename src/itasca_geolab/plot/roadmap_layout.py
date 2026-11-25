"""Pure-Python cycle-aware Sugiyama layered layout engine (zero external binaries)."""
from __future__ import annotations

from collections import defaultdict
from typing import Any


def find_back_edges(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Identify cycle-forming back-edges via deterministic iterative DFS sorted by node id."""
    adj: dict[str, list[str]] = defaultdict(list)
    node_ids = sorted(str(n["id"]) for n in nodes)
    for e in edges:
        src = str(e["src"])
        dst = str(e["dst"])
        if src == dst:
            continue
        adj[src].append(dst)
    for k in adj:
        adj[k].sort()

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    back_edges: list[tuple[str, str]] = []
    seen_back: set[tuple[str, str]] = set()

    for start in node_ids:
        if state.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        state[start] = 1
        while stack:
            u, idx = stack[-1]
            nbrs = adj.get(u, ())
            if idx < len(nbrs):
                stack[-1] = (u, idx + 1)
                v = nbrs[idx]
                st = state.get(v, 0)
                if st == 0:
                    state[v] = 1
                    stack.append((v, 0))
                elif st == 1 and (u, v) not in seen_back:
                    seen_back.add((u, v))
                    back_edges.append((u, v))
            else:
                state[u] = 2
                stack.pop()
    return back_edges


def is_acyclic(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> bool:
    return len(find_back_edges(nodes, edges)) == 0


def assign_layers(nodes: list[dict[str, Any]], dag_edges: list[dict[str, Any]]) -> dict[str, int]:
    """Longest-path layering guaranteeing layer[dst] > layer[src] for every DAG edge."""
    node_ids = sorted(str(n["id"]) for n in nodes)
    preds: dict[str, list[str]] = defaultdict(list)
    succs: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in node_ids}

    for e in dag_edges:
        u, v = str(e["src"]), str(e["dst"])
        if u == v or u not in indeg or v not in indeg:
            continue
        succs[u].append(v)
        preds[v].append(u)
        indeg[v] += 1

    # Kahn topological sort with deterministic sorted queue
    ready = sorted(nid for nid, d in indeg.items() if d == 0)
    topo: list[str] = []
    while ready:
        u = ready.pop(0)
        topo.append(u)
        for v in sorted(succs[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                ready.append(v)
                ready.sort()

    layers: dict[str, int] = {nid: 0 for nid in node_ids}
    for u in topo:
        if preds[u]:
            layers[u] = max(layers[p] + 1 for p in preds[u])
    return layers


def _expand_long_edges(
    node_ids: list[str],
    layers: dict[str, int],
    dag_edges: list[dict[str, Any]],
) -> tuple[dict[int, list[str]], list[dict[str, str]], dict[str, dict[str, Any]]]:
    by_layer: dict[int, list[str]] = defaultdict(list)
    for nid in node_ids:
        by_layer[layers[nid]].append(nid)
    for lv in by_layer:
        by_layer[lv].sort()

    seg_edges: list[dict[str, str]] = []
    dummies: dict[str, dict[str, Any]] = {}
    d_seq = 0

    for idx, e in enumerate(dag_edges):
        u, v = str(e["src"]), str(e["dst"])
        lu, lv = layers[u], layers[v]
        if lv - lu <= 1:
            seg_edges.append({"src": u, "dst": v, "orig_idx": str(idx)})
            continue
        prev = u
        for mid_l in range(lu + 1, lv):
            d_id = f"__dummy_{d_seq}"
            d_seq += 1
            dummies[d_id] = {"id": d_id, "layer": mid_l, "orig_idx": idx}
            by_layer[mid_l].append(d_id)
            seg_edges.append({"src": prev, "dst": d_id, "orig_idx": str(idx)})
            prev = d_id
        seg_edges.append({"src": prev, "dst": v, "orig_idx": str(idx)})
    return dict(by_layer), seg_edges, dummies


def count_crossings(order: dict[int, list[str]], edges: list[dict[str, Any]]) -> int:
    layer_levels = sorted(order.keys())
    pos: dict[str, tuple[int, int]] = {}
    for lv in layer_levels:
        for i, nid in enumerate(order[lv]):
            pos[nid] = (lv, i)

    crossings = 0
    for i in range(len(layer_levels) - 1):
        l1, l2 = layer_levels[i], layer_levels[i + 1]
        between: list[tuple[int, int]] = []
        for e in edges:
            u, v = str(e["src"]), str(e["dst"])
            pu, pv = pos.get(u), pos.get(v)
            if pu and pv and pu[0] == l1 and pv[0] == l2:
                between.append((pu[1], pv[1]))
        for a in range(len(between)):
            u1, v1 = between[a]
            for b in range(a + 1, len(between)):
                u2, v2 = between[b]
                if (u1 < u2 and v1 > v2) or (u1 > u2 and v1 < v2):
                    crossings += 1
    return crossings


def barycenter_order(
    init_order: dict[int, list[str]],
    edges: list[dict[str, Any]],
    *,
    sweeps: int = 24,
) -> dict[int, list[str]]:
    order = {lv: list(items) for lv, items in init_order.items()}
    levels = sorted(order.keys())
    if len(levels) <= 1:
        return order

    up_nbrs: dict[str, list[str]] = defaultdict(list)
    dn_nbrs: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        u, v = str(e["src"]), str(e["dst"])
        dn_nbrs[u].append(v)
        up_nbrs[v].append(u)

    def _sort_layer(lv: int, ref_lv: int, nbr_map: dict[str, list[str]]) -> None:
        ref_pos = {nid: idx for idx, nid in enumerate(order[ref_lv])}
        cur_pos = {nid: idx for idx, nid in enumerate(order[lv])}

        def _key(nid: str) -> tuple[float, int, str]:
            vals = [ref_pos[nb] for nb in nbr_map.get(nid, ()) if nb in ref_pos]
            bc = (sum(vals) / len(vals)) if vals else float(cur_pos[nid])
            return (bc, cur_pos[nid], nid)

        order[lv].sort(key=_key)

    best_order = {lv: list(items) for lv, items in order.items()}
    best_cross = count_crossings(best_order, edges)

    for _ in range(max(1, sweeps)):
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
    lane_gap: float = 0.95,
    sweeps: int = 24,
) -> dict[str, Any]:
    """Compute deterministic top-to-bottom coordinates and outer-arc back-edge lanes."""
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
        is_back = (src, dst) in back_set or str(e.get("kind") or "") in ("coupling", "calibration", "feedback") and (src, dst) in back_set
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

    # Top-to-bottom: lv=0 at top, descending y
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

    # Route each back-edge along staggered outer right lanes
    back_routes: list[dict[str, Any]] = []
    back_sorted = sorted(back_edge_objs, key=lambda b: (layers.get(str(b["src"]), 0), str(b["src"]), str(b["dst"])))
    for lane_idx, be in enumerate(back_sorted):
        lane_x = round(max_right + lane_gap * (lane_idx + 1) + 0.55, 4)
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
