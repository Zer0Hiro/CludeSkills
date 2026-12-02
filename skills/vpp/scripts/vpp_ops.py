"""More vpp_edit commands: layout helpers, relationship editing, notes / classes / members,
diagram copy, puml export, puml sync, sequence edits, undo. Registered in COMMANDS (see bottom);
vpp_edit.py dispatches to them.
"""
import glob
import hashlib
import os
import re
import shutil
import sys
import tempfile
import time

import vpplib
from vppformat import Attr, Bare, Obj, Ref, attrs_set, parse, serialize

ID_RE = r"[A-Za-z0-9._]"
REL_KIND = {"Association": "association", "Generalization": "generalization", "Realization": "realization",
            "Dependency": "dependency", "Include": "include", "Extend": "extend", "Anchor": "anchor"}
VIS_SYM = {66: "-", 67: "#", 68: "~", 71: "+"}
SEQ_GAP, SELF_EXTRA = 34, 22


# ====================================================================== helpers
def kind_of(d):
    return {"ClassDiagram": "class", "UseCaseDiagram": "usecase", "ActivityDiagram": "activity",
            "InteractionDiagram": "sequence"}.get(d.row["DIAGRAM_TYPE"], "class")


def builder_for(ed, d, shapes=()):
    """spec2vpp.Builder bound to an existing diagram; shapes are registered under their shape id."""
    import spec2vpp
    b = spec2vpp.Builder(ed.p, {"diagram": {"type": kind_of(d), "name": d.obj.name}, "nodes": [], "edges": []})
    b.d = d
    for s in shapes:
        register(ed, b, s)
    return b


def register(ed, b, s):
    m = ed.p.models.get(s.row["MODEL_ELEMENT_ID"])
    b.models[s.id], b.shapes[s.id] = m, s
    kind = {"Package": "package", "System": "system", "NOTE": "note"}.get(s.row["SHAPE_TYPE"], "class")
    b.nodes[s.id] = {"id": s.id, "kind": kind}
    return s.id


def set_abs(ed, s, x, y):
    px, py = ed.p.abs_pos(ed.p.shapes[s.row["PARENT_ID"]]) if s.row["PARENT_ID"] else (0, 0)
    s.obj["x"], s.obj["y"] = Bare(round(x - px)), Bare(round(y - py))
    s.touch()


def center(ed, s):
    x, y, w, h = ed.box(s)
    return x + w / 2, y + h / 2


def conn_shapes(ed, d):
    return [s for s in ed.p.shapes_of(d.id) if "_points" in s.obj.fields]


def abs_points(ed, s):
    rel = [tuple(int(float(v)) for v in pt.split(",")) for pt in str(s.obj["_points"]).split(";") if pt]
    fx, fy = ed.p.abs_pos(ed.p.shapes[s.obj["_fromShape"].last])
    tx, ty = ed.p.abs_pos(ed.p.shapes[s.obj["_toShape"].last])
    return [(a + fx, b + fy) for a, b in rel[:-1]] + [(rel[-1][0] + tx, rel[-1][1] + ty)]


def rel_kind(ed, rel):
    k = REL_KIND.get(rel.row["MODEL_TYPE"], rel.row["MODEL_TYPE"].lower())
    if k == "association":
        for key in ("from", "to"):
            e = rel.obj.get(key)
            if isinstance(e, Obj) and e.get("aggregationKind") is not None:
                return {66: "aggregation", 67: "composition"}.get(int(e["aggregationKind"]), k)
    return k


def conns_between(ed, d, a, b, kind=None):
    sa, sb = ed.shape(d, a), ed.shape(d, b)
    out = []
    for s in conn_shapes(ed, d):
        f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
        if isinstance(f, Ref) and isinstance(t, Ref) and {f.last, t.last} == {sa.id, sb.id}:
            rel = ed.p.models.get(s.row["MODEL_ELEMENT_ID"])
            if rel is not None and (kind is None or rel_kind(ed, rel) == kind
                                    or rel.row["MODEL_TYPE"].lower() == kind):
                out.append(s)
    return out, sa, sb


def pick_conn(ed, d, a, b, kind=None):
    cs, sa, sb = conns_between(ed, d, a, b, kind)
    if not cs:
        sys.exit(f"no {kind + ' ' if kind else ''}relationship between {a!r} and {b!r} on {d.obj.name!r}")
    if len(cs) > 1:
        kinds = ", ".join(rel_kind(ed, ed.p.models[s.row["MODEL_ELEMENT_ID"]]) for s in cs)
        sys.exit(f"{len(cs)} relationships between {a!r} and {b!r} ({kinds}); pick one with --kind")
    return cs[0], sa, sb


def end_of(rel, model_id):
    for key in ("from", "to"):
        e = rel.obj.get(key)
        if isinstance(e, Obj) and isinstance(e.get("EndModelElement"), Ref) and e["EndModelElement"].last == model_id:
            return e
    return None


def free_spot(ed, d, w, h, near=(), inside=None, gap=60, avoid_extra=()):
    """Top-left for a w x h box: beside one of the `near` shapes, not overlapping other boxes,
    and not inside packages other than `inside` (+ its ancestors)."""
    boxes = []
    allowed = set()
    if inside is not None:
        cur = inside
        while cur is not None:
            allowed.add(cur.id)
            cur = ed.p.shapes.get(cur.row["PARENT_ID"]) if cur.row["PARENT_ID"] else None
    for s in ed.p.shapes_of(d.id):
        if "_points" in s.obj.fields or s.id in allowed:
            continue
        boxes.append(ed.box(s))
    boxes += list(avoid_extra)

    def ok(x, y):
        return all(not (x < bx + bw + 20 and bx < x + w + 20 and y < by + bh + 20 and by < y + h + 20)
                   for bx, by, bw, bh in boxes)
    if near:
        # Candidates: beside each neighbour, then widening rings around the first one. Score =
        # distance to the neighbours + a heavy cost for every px the box sticks out of `inside`
        # (a package that grows pushes into its neighbours).
        cb = [ed.box(s) for s in near]
        mx = sum(b[0] + b[2] / 2 for b in cb) / len(cb)
        my = sum(b[1] + b[3] / 2 for b in cb) / len(cb)
        cands = []
        for x, y, bw, bh in cb:
            cands += [(x + bw + gap, y), (x, y + bh + gap), (x - w - gap, y), (x, y - h - gap),
                      (x + bw + gap, y + bh + gap), (x - w - gap, y + bh + gap)]
        x, y, bw, bh = cb[0]
        cx0, cy0 = x + bw / 2, y + bh / 2
        for r in range(gap, 1600, 40):
            for t in range(-r, r + 1, 40):
                for px_, py_ in ((cx0 + t, cy0 - r), (cx0 + t, cy0 + r), (cx0 - r, cy0 + t), (cx0 + r, cy0 + t)):
                    cands.append((int(px_ - w / 2), int(py_ - h / 2)))
        if inside is not None:
            ix, iy, iw, ih = ed.box(inside)
            lo_x, lo_y, hi_x, hi_y = ix + 30, iy + 40, ix + iw - 30, iy + ih - 30
        best = None
        for cx, cy in cands:
            if cx < 0 or cy < 0:
                continue
            score = abs(cx + w / 2 - mx) + abs(cy + h / 2 - my)
            if inside is not None:
                score += 8 * (max(0, lo_x - cx) + max(0, lo_y - cy)
                              + max(0, cx + w - hi_x) + max(0, cy + h - hi_y))
            if best is not None and score >= best[0]:
                continue
            if ok(cx, cy):
                best = (score, cx, cy)
        if best:
            return best[1], best[2]
    if inside is not None:
        kids = [ed.box(k) for k in ed.p.shapes_of(d.id) if k.row["PARENT_ID"] == inside.id
                and "_points" not in k.obj.fields]
        px, py, pw, ph = ed.box(inside)
        if kids:
            x0, y1 = min(k[0] for k in kids), max(k[1] + k[3] for k in kids)
            for dx in range(0, 3000, 80):
                if ok(x0 + dx, y1 + gap):
                    return x0 + dx, y1 + gap
        return px + 30, py + 70
    all_b = [ed.box(s) for s in ed.p.shapes_of(d.id) if "_points" not in s.obj.fields]
    if not all_b:
        return 100, 100
    return max(b[0] + b[2] for b in all_b) + gap, min(b[1] for b in all_b)


def wrap_ancestors(ed, d, s):
    """Grow / shrink the packages that contain s (innermost first)."""
    chain, cur = [], ed.p.shapes.get(s.row["PARENT_ID"]) if s.row["PARENT_ID"] else None
    while cur is not None:
        chain.append(cur)
        cur = ed.p.shapes.get(cur.row["PARENT_ID"]) if cur.row["PARENT_ID"] else None
    if chain:
        ed.wrap(d, ["/".join(ed.path_of(c)) for c in chain])


# ====================================================================== layout helpers
def cmd_align(ed, a):
    d = ed.diagram(a.diagram)
    mode, names = a.args[0], a.args[1:]
    if mode not in ("top", "bottom", "left", "right", "middle", "center") or len(names) < 1:
        sys.exit("align top|bottom|left|right|middle|center NAME NAME ... (first one is the reference)")
    ss = [s for n in names for s in ed.shapes_matching(d, n)]
    rx, ry, rw, rh = ed.box(ss[0])
    for s in ss[1:]:
        x, y, w, h = ed.box(s)
        nx, ny = {"top": (x, ry), "bottom": (x, ry + rh - h), "left": (rx, y), "right": (rx + rw - w, y),
                  "middle": (x, ry + rh / 2 - h / 2), "center": (rx + rw / 2 - w / 2, y)}[mode]
        set_abs(ed, s, nx, ny)
    print(f"aligned {len(ss) - 1} shape(s) {mode} with {ed.ename(ss[0])!r}")
    ed.reroute(d, [ed.ename(s) for s in ss])


def cmd_distribute(ed, a):
    d = ed.diagram(a.diagram)
    axis, names = a.args[0], a.args[1:]
    if axis not in ("h", "v"):
        sys.exit("distribute h|v NAME NAME NAME ... [--gap N]")
    ss = [s for n in names for s in ed.shapes_matching(d, n)]
    if len(ss) < 2:
        sys.exit("distribute: need at least 2 shapes")
    i = 0 if axis == "h" else 1
    ss.sort(key=lambda s: ed.box(s)[i])
    bx = [ed.box(s) for s in ss]
    if a.gap is not None:
        gap = a.gap
    else:
        span = bx[-1][i] + bx[-1][i + 2] - bx[0][i]
        gap = (span - sum(b[i + 2] for b in bx)) / (len(bx) - 1)
    pos = bx[0][i]
    for s, b in zip(ss, bx):
        set_abs(ed, s, pos if i == 0 else b[0], pos if i == 1 else b[1])
        pos += b[i + 2] + gap
    print(f"distributed {len(ss)} shape(s) {'horizontally' if i == 0 else 'vertically'}, gap {round(gap)}")
    ed.reroute(d, [ed.ename(s) for s in ss])


def cmd_swap(ed, a):
    d = ed.diagram(a.diagram)
    sa, sb = ed.shape(d, a.args[0]), ed.shape(d, a.args[1])
    (ax, ay, _, _), (bx, by, _, _) = ed.box(sa), ed.box(sb)
    set_abs(ed, sa, bx, by)
    set_abs(ed, sb, ax, ay)
    print(f"swapped {a.args[0]!r} and {a.args[1]!r}")
    ed.reroute(d, a.args[:2])


def cmd_route(ed, a):
    """route A B --from SIDE --to SIDE [--mid N]: force one line's sides (until it is re-routed again)."""
    import puml_class
    d = ed.diagram(a.diagram)
    s, sa, sb = pick_conn(ed, d, a.args[0], a.args[1], a.kind)
    fs, ts = a.from_side, a.to_side
    if fs not in ("top", "bottom", "left", "right") or ts not in ("top", "bottom", "left", "right"):
        sys.exit("route: --from and --to must be top|bottom|left|right")
    if s.obj["_fromShape"].last != sa.id:  # the line is stored the other way round
        sa, sb, fs, ts = sb, sa, ts, fs
    ba, bb = ed.box(sa), ed.box(sb)
    p, q = puml_class._side_point(ba, fs), puml_class._side_point(bb, ts)
    vert = ("top", "bottom")
    if fs in vert and ts in vert:
        if fs == ts:
            mid = a.mid if a.mid is not None else (min(ba[1], bb[1]) - 30 if fs == "top" else
                                                  max(ba[1] + ba[3], bb[1] + bb[3]) + 30)
        else:
            mid = a.mid if a.mid is not None else (p[1] + q[1]) / 2
        pts = puml_class._path("VV", p, q, mid)
    elif fs not in vert and ts not in vert:
        if fs == ts:
            mid = a.mid if a.mid is not None else (min(ba[0], bb[0]) - 30 if fs == "left" else
                                                  max(ba[0] + ba[2], bb[0] + bb[2]) + 30)
        else:
            mid = a.mid if a.mid is not None else (p[0] + q[0]) / 2
        pts = puml_class._path("HH", p, q, mid)
    elif fs in vert:
        pts = puml_class._path("VH", p, q)
    else:
        pts = puml_class._path("HV", p, q)
    pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
    ed.set_points(s, sa, sb, pts)
    print(f"routed {a.args[0]} - {a.args[1]}: {fs} -> {ts} ({len(pts) - 2} bend(s)); "
          "a later reroute/wrap/move of these shapes re-routes it automatically")


def cmd_label_pos(ed, a):
    d = ed.diagram(a.diagram)
    s, _, _ = pick_conn(ed, d, a.args[0], a.args[1], a.kind)
    dx, dy = int(a.args[2]), int(a.args[3])
    cap = s.obj.get("_captionUIModel")
    if not isinstance(cap, list):
        sys.exit("that line has no label")
    attrs_set(cap, "x", Bare(int(vpplib.cap_get(cap, "x", 0)) + dx))
    attrs_set(cap, "y", Bare(int(vpplib.cap_get(cap, "y", 0)) + dy))
    s.touch()
    print(f"moved the label of {a.args[0]} - {a.args[1]} by ({dx}, {dy})")


# ====================================================================== relationships
def add_relation(ed, d, a, b, kind, label=None, mult=(None, None), role=(None, None), stereo=None):
    sa, sb = ed.shape(d, a), ed.shape(d, b)
    bld = builder_for(ed, d, (sa, sb))
    e = {"label": label, "stereotype": stereo, "points": [center(ed, sa), center(ed, sb)]}
    if kind in ("generalization", "realization"):   # A extends / implements B; VP stores parent first
        e.update({"kind": kind, "from": sb.id, "to": sa.id})
    elif kind in ("dependency", "include", "extend", "anchor"):
        e.update({"kind": kind, "from": sa.id, "to": sb.id})
    elif kind in ("association", "aggregation", "composition"):
        agg = {"aggregation": "shared", "composition": "composite"}.get(kind)
        e.update({"kind": "association", "from": sa.id, "to": sb.id,
                  "from_end": {"role": role[0], "multiplicity": mult[0], "aggregation": agg,
                               "navigable": None},
                  "to_end": {"role": role[1], "multiplicity": mult[1], "aggregation": None,
                             "navigable": None}})
    else:
        sys.exit(f"unknown kind {kind!r}: association, aggregation, composition, generalization, realization, "
                 "dependency, include, extend")
    bld.add_edge(e)
    ed.reroute(d, [a, b])


def cmd_add_relation(ed, a):
    d = ed.diagram(a.diagram)
    if len(a.args) < 2:
        sys.exit("add-relation A B --kind K [--label T] [--mult M_A M_B] [--role R_A R_B] [--stereotype S]")
    add_relation(ed, d, a.args[0], a.args[1], a.kind or "association", a.label,
                 tuple(a.mult or (None, None)), tuple(a.role or (None, None)), a.stereotype)
    print(f"added {a.kind or 'association'} {a.args[0]} -> {a.args[1]}" + (f" [{a.label}]" if a.label else ""))


def cmd_delete_relation(ed, a):
    d = ed.diagram(a.diagram)
    s, _, _ = pick_conn(ed, d, a.args[0], a.args[1], a.kind)
    rel = ed.p.models[s.row["MODEL_ELEMENT_ID"]]
    k = rel_kind(ed, rel)
    ed.delete_models({rel.id})
    print(f"deleted {k} {a.args[0]} - {a.args[1]}")


def _move_ref(model, src_key, dst_key, pred):
    lst = model.obj.get(src_key) or []
    keep = [r for r in lst if not pred(r)]
    moved = [r for r in lst if pred(r)]
    model.obj[src_key] = keep or None
    if moved:
        cur = model.obj.get(dst_key)
        model.obj[dst_key] = (cur if isinstance(cur, list) else []) + moved
    model.touch()


def cmd_reverse(ed, a):
    d = ed.diagram(a.diagram)
    s, _, _ = pick_conn(ed, d, a.args[0], a.args[1], a.kind)
    p = ed.p
    rel = p.models[s.row["MODEL_ELEMENT_ID"]]
    if rel.row["MODEL_TYPE"] == "Association":
        e0, e1 = rel.obj["from"], rel.obj["to"]
        m0, m1 = p.models[e0["EndModelElement"].last], p.models[e1["EndModelElement"].last]
        rel.obj["from"], rel.obj["to"] = e1, e0
        e1["Direction"], e0["Direction"] = Bare(0), Bare(1)
        _move_ref(m0, "FromEndRelationships", "ToEndRelationships", lambda r: r.path.endswith("$" + e0.id))
        _move_ref(m1, "ToEndRelationships", "FromEndRelationships", lambda r: r.path.endswith("$" + e1.id))
    else:
        fm, tm = rel.obj["fromModel"], rel.obj["toModel"]
        rel.obj["fromModel"], rel.obj["toModel"] = tm, fm
        is_rel = lambda r: isinstance(r, Ref) and r.last == rel.id  # noqa: E731
        _move_ref(p.models[fm.last], "FromSimpleRelationships", "ToSimpleRelationships", is_rel)
        _move_ref(p.models[tm.last], "ToSimpleRelationships", "FromSimpleRelationships", is_rel)
    rel.touch()
    for c in [x for x in p.shapes.values() if x.row["MODEL_ELEMENT_ID"] == rel.id]:
        pts = abs_points(ed, c)
        f, t = c.obj["_fromShape"], c.obj["_toShape"]
        c.obj["_fromShape"], c.obj["_toShape"] = t, f
        ed.set_points(c, p.shapes[t.last], p.shapes[f.last], pts[::-1])
    print(f"reversed {rel_kind(ed, rel)} {a.args[0]} - {a.args[1]}")
    ed.reroute(d, a.args[:2])


def cmd_set_kind(ed, a):
    d = ed.diagram(a.diagram)
    x, y, new = a.args[0], a.args[1], a.args[2]
    s, sa, sb = pick_conn(ed, d, x, y, a.kind)
    rel = ed.p.models[s.row["MODEL_ELEMENT_ID"]]
    fam = ("association", "aggregation", "composition")
    if rel.row["MODEL_TYPE"] == "Association" and new in fam:
        whole = ed.p.models[sa.row["MODEL_ELEMENT_ID"]].id   # X is the whole
        for key in ("from", "to"):
            e = rel.obj[key]
            if e["EndModelElement"].last == whole and new != "association":
                e["aggregationKind"] = Bare({"aggregation": 66, "composition": 67}[new])
            else:
                e.fields.pop("aggregationKind", None)
        rel.touch()
        print(f"{x} - {y} is now {new}" + (f" ({x} is the whole)" if new != "association" else ""))
        return
    label = rel.obj.name
    ed.delete_models({rel.id})
    add_relation(ed, d, x, y, new, label)
    print(f"{x} - {y} re-created as {new} (label kept; association end details are not carried over)")


def cmd_set_end(ed, a):
    d = ed.diagram(a.diagram)
    x, y, at = a.args[0], a.args[1], a.args[2]
    s, _, _ = pick_conn(ed, d, x, y, a.kind)
    rel = ed.p.models[s.row["MODEL_ELEMENT_ID"]]
    if rel.row["MODEL_TYPE"] != "Association":
        sys.exit("set-end works on associations (and aggregation / composition)")
    e = end_of(rel, ed.shape(d, at).row["MODEL_ELEMENT_ID"])
    if e is None:
        sys.exit(f"{at!r} is not an end of that relationship")
    if a.mult is not None:
        e["multiplicity"] = a.mult[0] if a.mult[0] not in ("", "-") else None
    if a.role is not None:
        e.name = a.role[0] if a.role[0] not in ("", "-") else None
    if a.navigable is not None:
        e["navigable"] = Bare(0 if a.navigable in ("yes", "true", "on") else 2)
    rel.touch()
    print(f"updated the {at} end of {x} - {y}")


# ====================================================================== notes / classes / members
def cmd_add_note(ed, a):
    d = ed.diagram(a.diagram)
    text = a.args[0].replace("\\n", "\n")
    on = [ed.shape(d, n) for n in (a.on or [])]
    lines = text.split("\n")
    w = min(max(8 * max(len(l) for l in lines) + 24, 80), 420)
    h = 16 * len(lines) + 14
    x, y = (a.at if a.at else free_spot(ed, d, w, h, near=on))
    bld = builder_for(ed, d, on)
    bld.add_node({"id": "note", "kind": "note", "name": text, "x": x, "y": y, "w": w, "h": h})
    for s in on:
        bld.add_edge({"kind": "anchor", "from": "note", "to": s.id, "points": [(x + w / 2, y + h / 2), center(ed, s)]})
    print(f"added note at ({x}, {y})" + (f" attached to {', '.join(a.on)}" if on else ""))
    if on:
        ed.reroute(d, a.on)


def cmd_add_class(ed, a):
    import puml_class
    d = ed.diagram(a.diagram)
    name = a.args[0]
    kind = a.kind or "class"
    if kind not in ("class", "abstract", "interface", "enum"):
        sys.exit("add-class NAME --kind class|abstract|interface|enum [--in PACKAGE] [--at X Y] "
                 "[--stereotype S] [--member TEXT ...]")
    n = {"id": "new", "kind": "class" if kind == "abstract" else kind, "name": name, "abstract": kind == "abstract",
         "stereotypes": [a.stereotype] if a.stereotype else [], "attributes": [], "operations": [], "literals": []}
    for t in a.member or []:
        if kind == "enum" and re.fullmatch(r"\w+", t.strip()):
            n["literals"].append(t.strip())
            continue
        it = puml_class.parse_member(t)
        if it:
            n["attributes" if it["kind"] == "attribute" else "operations"].append(it)
    n["w"], n["h"] = puml_class.vp_class_size(n)
    parent = ed.shape(d, a.inside) if a.inside else None
    bld = builder_for(ed, d, [parent] if parent else [])
    if parent:
        n["parent"] = parent.id
    n["x"], n["y"] = a.at if a.at else free_spot(ed, d, n["w"], n["h"], inside=parent)
    bld.add_node(n)
    s = bld.shapes["new"]
    # same look as an existing class with the same stereotype
    if a.stereotype:
        for o in ed.p.shapes_of(d.id):
            m = ed.p.models.get(o.row["MODEL_ELEMENT_ID"])
            if o is s or m is None or m.row["MODEL_TYPE"] != "Class":
                continue
            sts = [ed.p.models[r.last].obj.name for r in (m.obj.get("stereotypes") or [])
                   if isinstance(r, Ref) and r.last in ed.p.models]
            if a.stereotype in sts:
                for k in ("_fillColor", "background", "_lineModel"):
                    if k in o.obj.fields:
                        s.obj[k] = parse(serialize(Obj("x", "x", "X", {k: o.obj[k]})))[k]
                break
    print(f"added {kind} {name!r} at ({n['x']}, {n['y']}) size {n['w']}x{n['h']}" + (f" in {a.inside}" if parent else ""))
    if parent:
        wrap_ancestors(ed, d, s)


def cmd_edit_member(ed, a):
    import puml_class
    cname, mname, text = a.args[0], a.args[1], a.args[2]
    m = ed.model(cname, "Class")
    kids = m.obj.get("Child") or []
    for i, k in enumerate(kids):
        if isinstance(k, Obj) and k.name == mname:
            b = ed.builder()
            if k.type == "EnumerationLiteral":
                new = b.nested("EnumerationLiteral", text.strip(), {"classifiers": [ed.p.mref(m.id)]})
            else:
                it = puml_class.parse_member(text)
                if it is None:
                    sys.exit(f"can't parse member {text!r}")
                new = b.member_obj(it)
            new.id = k.id
            kids[i] = new
            m.obj["Child"] = kids
            m.touch()
            ed._fit_views(m)
            print(f"{cname}.{mname} is now {text!r}")
            return
    sys.exit(f"{cname} has no member {mname!r}")


def cmd_reorder_members(ed, a):
    cname, names = a.args[0], a.args[1:]
    m = ed.model(cname, "Class")
    kids = [k for k in (m.obj.get("Child") or [])]
    first = [k for n in names for k in kids if isinstance(k, Obj) and k.name == n]
    rest = [k for k in kids if not any(k is f for f in first)]
    m.obj["Child"] = first + rest
    m.touch()
    print(f"{cname}: " + ", ".join(k.name for k in m.obj["Child"] if isinstance(k, Obj)))


# ====================================================================== diagrams
def _all_obj_ids(o, out):
    if isinstance(o, Obj):
        out.append(o.id)
        for v in o.fields.values():
            _all_obj_ids(v, out)
    elif isinstance(o, list):
        for v in o:
            _all_obj_ids(v.value if isinstance(v, Attr) else v, out)


def _remap_str(text, idmap):
    if not idmap or not text:
        return text
    pat = re.compile(rf"(?<!{ID_RE})(" + "|".join(re.escape(k) for k in sorted(idmap, key=len, reverse=True))
                     + rf")(?!{ID_RE})")
    return pat.sub(lambda m: idmap[m.group(1)], text)


def _remap(obj, idmap):
    return parse(_remap_str(serialize(obj), idmap))


def cmd_rename_diagram(ed, a):
    d = ed.diagram(a.args[0])
    d.obj.name = a.args[1]
    d.touch()
    print(f"diagram {a.args[0]!r} is now {a.args[1]!r}")


def _copy_shapes(src, d, dst, new_did, idmap):
    """Copy d's shapes into dst (ids remapped by idmap, which must already hold model ids)."""
    shapes = src.shapes_of(d.id)
    for s in shapes:
        idmap[s.id] = dst.new_id()
        nested = []
        _all_obj_ids(s.obj, nested)
        for i in nested[1:]:
            idmap.setdefault(i, dst.new_id())
    idmap[d.id] = new_did
    out = []
    for s in shapes:
        o = _remap(s.obj, idmap)
        row = dict(s.row)
        row["ID"], row["DIAGRAM_ID"] = idmap[s.id], new_did
        row["PARENT_ID"] = idmap.get(s.row["PARENT_ID"]) if s.row["PARENT_ID"] else None
        row["MODEL_ELEMENT_ID"] = idmap.get(s.row["MODEL_ELEMENT_ID"], s.row["MODEL_ELEMENT_ID"])
        if row.get("COMPOSITE_MODEL_ELEMENT_ADDRESS"):
            row["COMPOSITE_MODEL_ELEMENT_ADDRESS"] = _remap_str(row["COMPOSITE_MODEL_ELEMENT_ADDRESS"], idmap)
        rec = vpplib.Rec("DIAGRAM_ELEMENT", row, o)
        rec.new = True
        dst.shapes[rec.id] = rec
        out.append(rec)
    nd = _remap(d.obj, idmap)
    return nd, out


def _add_views(p, new_did, shapes):
    for s in shapes:
        mid = s.row["MODEL_ELEMENT_ID"]
        if mid and mid in p.models:
            p._list_add(p.models[mid], "_modelViews",
                        Obj(p.new_id(), "View", "ModelView", {"container": Ref(new_did), "view": s.id}))


def cmd_duplicate_diagram(ed, a):
    p = ed.p
    d = ed.diagram(a.args[0])
    if d.row["DIAGRAM_TYPE"] == "InteractionDiagram":
        sys.exit("duplicate-diagram: sequence diagrams share their frame model; not supported")
    new_did = p.new_id()
    nd, shapes = _copy_shapes(p, d, p, new_did, {})
    nd.id, nd.name = new_did, a.args[1]
    rec = vpplib.Rec("DIAGRAM", dict(d.row, ID=new_did, NAME=a.args[1]), nd)
    rec.new = True
    p.diagrams[new_did] = rec
    p.root_diagrams["Child"].append(Ref(new_did))
    _add_views(p, new_did, shapes)
    print(f"duplicated {a.args[0]!r} as {a.args[1]!r} ({len(shapes)} shapes, same model elements)")


def _valid_ref(r, valid):
    return all(x in valid for x in r.path.split("$")[0].split(":") if x)


def _prune(o, valid):
    """Drop references to ids that don't exist (lists) / clear them (single fields)."""
    if isinstance(o, Obj):
        for k, v in list(o.fields.items()):
            if isinstance(v, Ref) and not _valid_ref(v, valid):
                o.fields[k] = None
            elif isinstance(v, list):
                nv = []
                for it in v:
                    if isinstance(it, Ref) and not _valid_ref(it, valid):
                        continue
                    if isinstance(it, Obj) and it.type == "ModelView":
                        c = it.get("container")
                        if isinstance(c, Ref) and c.last not in valid:
                            continue
                    _prune(it.value if isinstance(it, Attr) else it, valid)
                    nv.append(it)
                o.fields[k] = nv if (nv or k != "_modelViews") else None
            else:
                _prune(v, valid)
        if "_masterViewId" in o.fields and o.fields["_masterViewId"] not in valid:
            views = o.fields.get("_modelViews") or []
            o.fields["_masterViewId"] = views[0]["view"] if views else None


def cmd_copy_diagram(ed, a):
    """copy-diagram NAME OTHER.vpp [--as NEW]: diagram + the model elements it shows, into another project
    (fresh ids; relationship folders and stereotypes are matched by name)."""
    src = ed.p
    d = ed.diagram(a.args[0])
    target = a.args[1]
    if d.row["DIAGRAM_TYPE"] == "InteractionDiagram":
        sys.exit("copy-diagram: sequence diagrams are not supported")
    if os.path.exists(target + ".lck"):
        sys.exit(f"{target} is open in Visual Paradigm; close it first")
    snapshot(target)
    dst = vpplib.Project.open(target)
    shapes = src.shapes_of(d.id)
    want = {s.row["MODEL_ELEMENT_ID"] for s in shapes} - {None}
    for mid in list(want):  # ancestors too
        cur = src.models[mid].row["PARENT_ID"]
        while cur:
            want.add(cur)
            cur = src.models[cur].row["PARENT_ID"]
    idmap = {}
    for mid in sorted(want):
        m = src.models[mid]
        t = m.row["MODEL_TYPE"]
        if t == "ModelRelationshipContainer":
            if m.row["PARENT_ID"]:
                idmap[mid] = dst.relationship_container(m.obj.name).id
            else:
                idmap[mid] = dst.relationship_container("Association").row["PARENT_ID"]
        else:
            idmap[mid] = dst.new_id()
    used = " ".join(serialize(src.models[mid].obj) for mid in want)
    for m in src.models.values():  # stereotypes used by copied elements, matched by name in the target
        if m.row["MODEL_TYPE"] == "Stereotype" and m.id in used:
            idmap[m.id] = dst.stereotype(m.obj.name, m.obj.get("baseType")).id
    copied = [mid for mid in want if src.models[mid].row["MODEL_TYPE"] != "ModelRelationshipContainer"]
    for mid in copied:
        nested = []
        _all_obj_ids(src.models[mid].obj, nested)
        for i in nested[1:]:
            idmap.setdefault(i, dst.new_id())
    new_did = dst.new_id()
    nd, new_shapes = _copy_shapes(src, d, dst, new_did, idmap)
    new_models = []
    for mid in copied:
        m = src.models[mid]
        o = _remap(m.obj, idmap)
        row = dict(m.row)
        row["ID"] = idmap[mid]
        row["PARENT_ID"] = idmap.get(m.row["PARENT_ID"]) if m.row["PARENT_ID"] else None
        rec = vpplib.Rec("MODEL_ELEMENT", row, o)
        rec.new = True
        dst.models[rec.id] = rec
        new_models.append(rec)
    for rec in new_models:
        par = rec.row["PARENT_ID"]
        if par is None:
            dst.root_models["Child"].append(Ref(rec.id))
        elif par in dst.models and not any(n.id == par for n in new_models):
            dst._list_add(dst.models[par], "Child", dst.mref(rec.id))
    nd.id = new_did
    nd.name = a.as_name or d.obj.name
    drec = vpplib.Rec("DIAGRAM", dict(d.row, ID=new_did, NAME=nd.name), nd)
    drec.new = True
    dst.diagrams[new_did] = drec
    dst.root_diagrams["Child"].append(Ref(new_did))
    valid = set(dst.models) | set(dst.shapes) | set(dst.diagrams)
    for store in (new_models, new_shapes, [drec]):
        for rec in store:
            ids = []
            _all_obj_ids(rec.obj, ids)
            valid.update(ids)
    for rec in new_models + new_shapes + [drec]:
        _prune(rec.obj, valid)
    dst.save()
    dst.close()
    print(f"copied {a.args[0]!r} into {target} as {nd.name!r}: {len(new_models)} model element(s), "
          f"{len(new_shapes)} shape(s)")


# ====================================================================== export to PlantUML
def _q(name):
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or "") else f'"{name}"'


def _stereos(ed, m):
    return [ed.p.models[r.last].obj.name for r in (m.obj.get("stereotypes") or [])
            if isinstance(r, Ref) and r.last in ed.p.models]


def _member_line(k):
    vis = VIS_SYM.get(int(k["visibility"])) if k.get("visibility") is not None else None
    pre = ("{static} " if k.get("scope") is not None and int(k["scope"]) == 65 else "") + \
          ("{abstract} " if k.get("abstract") else "") + (vis or "")
    if k.type == "Attribute":
        return pre + k.name + (f" : {k['type_string']}" if k.get("type_string") else "") + \
            (f" = {k['initialValue_string']}" if k.get("initialValue_string") else "")
    ps = ", ".join(f"{q.name} : {q['type_string']}" if q.get("type_string") else q.name
                   for q in (k.get("Child") or []) if isinstance(q, Obj))
    return pre + f"{k.name}({ps})" + (f" : {k['returnType_string']}" if k.get("returnType_string") else "")


def export_puml(ed, d):
    kind = kind_of(d)
    if kind in ("activity", "sequence"):
        sys.exit("export-puml supports class, package and use case diagrams")
    p = ed.p
    shapes = [s for s in p.shapes_of(d.id) if "_points" not in s.obj.fields]
    alias = {}
    out = ["@startuml", "set separator none"]
    if kind == "class":
        out.append("skinparam linetype ortho")
    for i, s in enumerate(shapes):
        m = p.models.get(s.row["MODEL_ELEMENT_ID"])
        nm = (m.obj.name if m is not None else "") or ""
        alias[s.id] = nm if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", nm) and \
            sum(1 for t in shapes if p.models.get(t.row["MODEL_ELEMENT_ID"]) is not None
                and p.models[t.row["MODEL_ELEMENT_ID"]].obj.name == nm) == 1 else f"E{i}"
    kids = {}
    for s in shapes:
        kids.setdefault(s.row["PARENT_ID"], []).append(s)

    def emit(s, ind):
        m = p.models.get(s.row["MODEL_ELEMENT_ID"])
        t = s.row["SHAPE_TYPE"]
        pad = "  " * ind
        nm = (m.obj.name if m is not None else "") or ""
        al = alias[s.id]
        named = f'"{nm}" as {al}' if al != nm else al
        sts = [x for x in (_stereos(ed, m) if m is not None else []) if x not in ("Interface", "enumeration")]
        st = "".join(f" <<{x}>>" for x in sts)
        if t in ("Package", "System"):
            out.append(f"{pad}{'package' if t == 'Package' else 'rectangle'} {named}{st} {{")
            for k in sorted(kids.get(s.id, []), key=lambda k: ed.box(k)[1:3]):
                emit(k, ind + 1)
            out.append(pad + "}")
        elif t == "Class":
            allst = _stereos(ed, m)
            kw = "interface" if "Interface" in allst else "enum" if "enumeration" in allst else \
                "abstract class" if m.obj.get("abstract") else "class"
            body = []
            for k in m.obj.get("Child") or []:
                if isinstance(k, Obj):
                    body.append(k.name if k.type == "EnumerationLiteral" else _member_line(k))
            out.append(f"{pad}{kw} {named}{st}" + (" {" if body else ""))
            for line in body:
                out.append(f"{pad}  {line}")
            if body:
                out.append(pad + "}")
        elif t == "Actor":
            out.append(f"{pad}actor {named}{st}")
        elif t == "UseCase":
            out.append(f'{pad}usecase "{nm}" as {al}{st}')
        elif t == "NOTE":
            text = (m.obj.get("documentation_plain") if m is not None else "") or ""
            out.append(f'{pad}note "{text.replace(chr(10), chr(92) + "n")}" as {al}')
    for s in sorted(kids.get(None, []), key=lambda k: ed.box(k)[1:3]):
        emit(s, 0)
    out.append("")
    for c in conn_shapes(ed, d):
        rel = p.models.get(c.row["MODEL_ELEMENT_ID"])
        f, t = c.obj["_fromShape"].last, c.obj["_toShape"].last
        if rel is None or f not in alias or t not in alias:
            continue
        A, B = alias[f], alias[t]
        lab = rel.obj.name or ""
        sts = _stereos(ed, rel)
        rt = rel.row["MODEL_TYPE"]
        if rt == "Generalization":
            out.append(f"{B} --|> {A}")
        elif rt == "Realization":
            out.append(f"{B} ..|> {A}")
        elif rt == "Include":
            out.append(f"{A} ..> {B} : <<include>>")
        elif rt == "Extend":
            out.append(f"{B} ..> {A} : <<extend>>")
        elif rt == "Anchor":
            out.append(f"{A} .. {B}")
        elif rt == "Dependency":
            text = " ".join([f"<<{x}>>" for x in sts] + ([lab] if lab else []))
            out.append(f"{A} ..> {B}" + (f" : {text}" if text else ""))
        elif rt == "Association":
            e0, e1 = rel.obj.get("from"), rel.obj.get("to")
            if c.obj["_fromShape"].last != f:
                e0, e1 = e1, e0

            def end_txt(e):
                parts = [x for x in ((e.name if e is not None else None), (e.get("multiplicity") if e is not None else None)) if x]
                return f' "{" ".join(parts)}"' if parts else ""

            def agg(e):
                k = e.get("aggregationKind") if e is not None else None
                return {66: "o", 67: "*"}.get(int(k)) if k is not None else None
            left = agg(e0) or ("<" if e0 is not None and e0.get("navigable") is not None and int(e0["navigable"]) == 0
                               and not (e1 is not None and e1.get("navigable") is not None and int(e1["navigable"]) == 0) else "")
            right = agg(e1) or (">" if e1 is not None and e1.get("navigable") is not None and int(e1["navigable"]) == 0
                                and not left else "")
            arrow = f"{left}--{right}" if kind == "class" else f"{left}--{right}".replace("--", "--")
            text = " ".join([f"<<{x}>>" for x in sts] + ([lab] if lab else []))
            out.append(f"{A}{end_txt(e0)} {arrow}{end_txt(e1)} {B}" + (f" : {text}" if text else ""))
    out.append("@enduml")
    return "\n".join(out) + "\n"


def cmd_export_puml(ed, a):
    d = ed.diagram(a.diagram)
    text = export_puml(ed, d)
    if a.args:
        with open(a.args[0], "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {a.args[0]} ({text.count(chr(10))} lines)")
    else:
        sys.stdout.write(text)


# ====================================================================== sync from PlantUML
def _spec_paths(spec):
    nodes = {n["id"]: n for n in spec["nodes"]}

    def path(n):
        parts = []
        cur = n
        while cur is not None:
            parts.append(cur.get("name") or "")
            cur = nodes.get(cur.get("parent"))
        return "/".join(reversed(parts))
    return {n["id"]: path(n) for n in spec["nodes"]}


def _member_sig(it):
    import puml_class
    if isinstance(it, str):
        it = puml_class.parse_member(it)
    if it is None:
        return None
    return ("S" if it.get("static") else "") + ("A" if it.get("abstract") else "") + puml_class.member_text(it)


def _vp_member_sig(k):
    import puml_class
    vis = {66: "private", 67: "protected", 68: "package", 71: "public"}.get(
        int(k["visibility"])) if k.get("visibility") is not None else None
    stat = k.get("scope") is not None and int(k["scope"]) == 65
    if k.type == "Attribute":
        it = {"kind": "attribute", "name": k.name, "type": k.get("type_string") or "", "visibility": vis,
              "default": k.get("initialValue_string")}
    else:
        it = {"kind": "operation", "name": k.name, "type": k.get("returnType_string") or "", "visibility": vis,
              "params": [{"name": q.name, "type": q.get("type_string") or ""} for q in (k.get("Child") or [])
                         if isinstance(q, Obj)]}
    return ("S" if stat else "") + ("A" if k.get("abstract") else "") + puml_class.member_text(it)


def _edge_key(kind, f, t, stereo=None):
    if kind in ("association", "anchor"):
        f, t = sorted((f, t))
    return (kind, f, t, stereo or "")


def cmd_sync(ed, a):
    """sync FILE.puml [-d D] [--keep-removed] [--dry-run]: apply what changed in the puml, keep the layout."""
    import puml2spec
    d = ed.diagram(a.diagram)
    spec = puml2spec.convert(a.args[0])
    if spec["diagram"]["type"] in ("sequence", "activity"):
        sys.exit("sync supports class, package and use case diagrams (re-convert sequence / activity ones)")
    p = ed.p
    spaths = _spec_paths(spec)
    snodes = {n["id"]: n for n in spec["nodes"]}
    have = {}
    for s in p.shapes_of(d.id):
        if "_points" in s.obj.fields or s.row["SHAPE_TYPE"] == "NOTE" or s.row["MODEL_ELEMENT_ID"] is None:
            continue
        have["/".join(ed.path_of(s))] = s
    by_name = {}
    for path, s in have.items():
        by_name.setdefault(path.split("/")[-1], []).append(s)
    match = {}
    for nid, path in spaths.items():
        if snodes[nid]["kind"] == "note":
            continue
        if path in have:
            match[nid] = have[path]
        elif len(by_name.get(path.split("/")[-1], [])) == 1:
            match[nid] = by_name[path.split("/")[-1]][0]
    matched_ids = {s.id for s in match.values()}
    added = [n for n in spec["nodes"] if n["id"] not in match and n["kind"] != "note"]
    removed = [s for s in have.values() if s.id not in matched_ids]
    plan = []
    plan += [f"+ {n['kind']} {spaths[n['id']]}" for n in added]
    if not a.keep_removed:
        plan += [f"- {s.row['SHAPE_TYPE']} {'/'.join(ed.path_of(s))}" for s in removed]
    # members / stereotypes / abstract of matched classes
    member_changes = []
    for nid, s in match.items():
        n = snodes[nid]
        m = p.models[s.row["MODEL_ELEMENT_ID"]]
        if n["kind"] not in ("class", "interface", "enum"):
            continue
        want = [_member_sig(it) for it in n.get("attributes", []) + n.get("operations", [])] + list(n.get("literals", []))
        cur = [(_vp_member_sig(k) if k.type != "EnumerationLiteral" else k.name)
               for k in (m.obj.get("Child") or []) if isinstance(k, Obj)]
        sts_want = list(n.get("stereotypes", []))
        sts_cur = [x for x in _stereos(ed, m) if x not in ("Interface", "enumeration")]
        if want != cur or sts_want != sts_cur or bool(n.get("abstract")) != bool(m.obj.get("abstract")):
            member_changes.append((nid, s, m))
            plan.append(f"~ {spaths[nid]} (members / stereotypes)")
    # relationships
    sid_of = {nid: s.id for nid, s in match.items()}
    vp_edges = {}
    for c in conn_shapes(ed, d):
        rel = p.models.get(c.row["MODEL_ELEMENT_ID"])
        if rel is None:
            continue
        k = REL_KIND.get(rel.row["MODEL_TYPE"])
        if k is None:
            continue
        f, t = c.obj["_fromShape"].last, c.obj["_toShape"].last
        if rel.row["MODEL_TYPE"] == "Association":
            e0 = rel.obj.get("from")
            if isinstance(e0, Obj) and ed.p.shapes[f].row["MODEL_ELEMENT_ID"] != e0["EndModelElement"].last:
                f, t = t, f
        sts = _stereos(ed, rel)
        vp_edges.setdefault(_edge_key(k, f, t, sts[0] if sts else None), []).append((c, rel))
    new_edges, upd_edges = [], []
    for e in spec["edges"]:
        if e["from"] not in sid_of and e["from"] in snodes and snodes[e["from"]]["kind"] == "note":
            continue
        f, t = sid_of.get(e["from"], e["from"]), sid_of.get(e["to"], e["to"])
        kind = e["kind"]
        if kind == "extend":
            f, t = t, f   # VP stores extend base -> extension
        key = _edge_key(kind, f, t, e.get("stereotype"))
        lst = vp_edges.get(key)
        if lst:
            c, rel = lst.pop(0)
            upd_edges.append((e, c, rel))
        else:
            new_edges.append(e)
            plan.append(f"+ {kind} {spaths.get(e['from'], e['from'])} -> {spaths.get(e['to'], e['to'])}"
                        + (f" [{e.get('label')}]" if e.get("label") else ""))
    gone_edges = [(c, rel) for lst in vp_edges.values() for c, rel in lst]
    if not a.keep_removed:
        for c, rel in gone_edges:
            plan.append(f"- {rel_kind(ed, rel)} {ed.ename(p.shapes[c.obj['_fromShape'].last])} -> "
                        f"{ed.ename(p.shapes[c.obj['_toShape'].last])}")
    for e, c, rel in upd_edges:
        if (e.get("label") or None) != (rel.obj.name or None):
            plan.append(f"~ label {rel.obj.name!r} -> {e.get('label')!r}")
    print("\n".join(plan) if plan else "no changes")
    if a.dry_run or not plan:
        ed.dry = True
        return
    # ---- apply
    bld = builder_for(ed, d, list(match.values()))
    for nid, s in match.items():
        bld.models[nid], bld.shapes[nid], bld.nodes[nid] = bld.models[s.id], s, dict(snodes[nid])
    placed = []
    for n in _parents_first(spec, added):
        n = dict(n)
        par = bld.shapes.get(n.get("parent")) if n.get("parent") else None
        neigh = []
        for e in spec["edges"]:
            o = e["to"] if e["from"] == n["id"] else e["from"] if e["to"] == n["id"] else None
            if o is not None and o in bld.shapes:
                neigh.append(bld.shapes[o])
        if n["kind"] in ("class", "interface", "enum"):
            import puml_class
            n["w"], n["h"] = puml_class.vp_class_size(n)
        n["x"], n["y"] = free_spot(ed, d, n["w"], n["h"], near=neigh, inside=par, avoid_extra=placed)
        placed.append((n["x"], n["y"], n["w"], n["h"]))
        bld.nodes[n["id"]] = n
        bld.add_node(n)
        print(f"placed {spaths[n['id']]} at ({n['x']}, {n['y']})")
    for nid, s, m in member_changes:
        n = snodes[nid]
        old = {k.name: k for k in (m.obj.get("Child") or []) if isinstance(k, Obj)}
        m.obj["Child"] = None
        bld.add_members(m, n)
        for k in m.obj.get("Child") or []:
            if k.name in old:
                k.id = old[k.name].id
        keep = [r for r in (m.obj.get("stereotypes") or []) if isinstance(r, Ref) and r.last in p.models
                and p.models[r.last].obj.name in ("Interface", "enumeration")]
        m.obj["stereotypes"] = keep + [Ref(p.stereotype(x, "Class").id) for x in n.get("stereotypes", [])] or None
        if n.get("abstract"):
            m.obj["abstract"] = True
        else:
            m.obj.fields.pop("abstract", None)
        m.touch()
        ed._fit_views(m)
    for e in new_edges:
        e = dict(e)
        e["points"] = [center(ed, bld.shapes[e["from"]]), center(ed, bld.shapes[e["to"]])]
        bld.add_edge(e)
    for e, c, rel in upd_edges:
        if (e.get("label") or None) != (rel.obj.name or None):
            p.rename_model(rel.id, e.get("label") or "")
        if rel.row["MODEL_TYPE"] == "Association":
            for key in ("from_end", "to_end"):
                se = e.get(key) or {}
                ve = end_of(rel, bld.models[e["from" if key == "from_end" else "to"]].id)
                if ve is None:
                    continue
                if se.get("multiplicity") != ve.get("multiplicity"):
                    ve["multiplicity"] = se.get("multiplicity")
                if (se.get("role") or None) != (ve.name or None):
                    ve.name = se.get("role")
                agg = {"shared": 66, "composite": 67}.get(se.get("aggregation"))
                if agg is None:
                    ve.fields.pop("aggregationKind", None)
                else:
                    ve["aggregationKind"] = Bare(agg)
            rel.touch()
    if not a.keep_removed:
        dead = {rel.id for c, rel in gone_edges} | {s.row["MODEL_ELEMENT_ID"] for s in removed}
        if dead:
            ed.delete_models(dead)
    ed.wrap(d, None)  # packages follow their (new) contents; re-routes every line
    print(f"sync: {len(added)} added, {0 if a.keep_removed else len(removed)} removed, "
          f"{len(member_changes)} class(es) updated, {len(new_edges)} line(s) added, "
          f"{0 if a.keep_removed else len(gone_edges)} line(s) removed")


def _parents_first(spec, nodes):
    ids = {n["id"] for n in nodes}
    byid = {n["id"]: n for n in spec["nodes"]}
    out, done = [], set()

    def visit(n):
        if n["id"] in done:
            return
        par = n.get("parent")
        if par in ids:
            visit(byid[par])
        done.add(n["id"])
        out.append(n)
    for n in nodes:
        visit(n)
    return out


# ====================================================================== sequence edits
def _seq_parts(ed, d):
    p = ed.p
    life = {s.id: s for s in p.shapes_of(d.id) if s.row["SHAPE_TYPE"] in ("InteractionLifeLine", "InteractionActor")}
    msgs = []
    for c in conn_shapes(ed, d):
        if c.row["SHAPE_TYPE"] == "Message":
            pts = abs_points(ed, c)
            msgs.append((min(pt[1] for pt in pts), c, pts))
    msgs.sort(key=lambda t: t[0])
    return life, msgs


def _shift_seq(ed, d, y0, delta):
    """Make room: everything at/after y0 moves down by delta; things spanning y0 grow."""
    p = ed.p
    life, msgs = _seq_parts(ed, d)
    for s in life.values():
        s.obj["height"] = Bare(int(s.obj["height"]) + delta)
        s.touch()
    for y, c, pts in msgs:
        if y >= y0:
            ed.set_points(c, p.shapes[c.obj["_fromShape"].last], p.shapes[c.obj["_toShape"].last],
                          [(x, yy + delta) for x, yy in pts])
    for s in p.shapes_of(d.id):
        t = s.row["SHAPE_TYPE"]
        if t not in ("Activation", "CombinedFragment", "InteractionOperand", "NOTE", "LostFoundMessageEnd"):
            continue
        x, y, w, h = ed.box(s)
        if y >= y0:
            set_abs(ed, s, x, y + delta)
        elif y + h > y0:
            s.obj["height"] = Bare(h + delta)
            s.touch()


def _renumber(ed, d):
    _, msgs = _seq_parts(ed, d)
    for i, (y, c, pts) in enumerate(msgs):
        rel = ed.p.models.get(c.row["MODEL_ELEMENT_ID"])
        if rel is not None and rel.obj.get("sequenceNumber") != str(i + 1):
            rel.obj["sequenceNumber"] = str(i + 1)
            rel.touch()


def _activation_at(ed, d, lifeline, y):
    best = None
    for s in ed.p.shapes_of(d.id):
        if s.row["SHAPE_TYPE"] != "Activation":
            continue
        addr = s.row["COMPOSITE_MODEL_ELEMENT_ADDRESS"] or ""
        if lifeline.row["MODEL_ELEMENT_ID"] not in addr.split("$")[0].split(":"):
            continue
        x, yy, w, h = ed.box(s)
        if yy <= y <= yy + h and (best is None or ed.box(best)[2] <= w and len(addr) > len(best.row["COMPOSITE_MODEL_ELEMENT_ADDRESS"])):
            best = s
    return best


def _msg_no(ed, d, tok):
    """Message number from a number or a message label (1-based, in top-to-bottom order)."""
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    _, msgs = _seq_parts(ed, d)
    hits = [i + 1 for i, (y, c, pts) in enumerate(msgs)
            if (ed.p.models.get(c.row["MODEL_ELEMENT_ID"]) is not None
                and ed.p.models[c.row["MODEL_ELEMENT_ID"]].obj.name == tok)]
    if not hits:
        sys.exit(f"no message labelled {tok!r}")
    if len(hits) > 1:
        sys.exit(f"{len(hits)} messages labelled {tok!r} (numbers {hits}); use the number")
    return hits[0]


def _room_after(ed, d, pts, y0):
    """Where to open a gap below message `pts` so the gap stays in that message's operand:
    if y0 is past the bottom of the innermost operand holding the message, start just inside it."""
    ya = max(pt[1] for pt in pts)
    ax0, ax1 = min(pt[0] for pt in pts), max(pt[0] for pt in pts)   # arrows may leave the frame: overlap is enough
    inner = None
    for s in ed.p.shapes_of(d.id):
        if s.row["SHAPE_TYPE"] == "InteractionOperand":
            ox, oy, ow, oh = ed.box(s)
            if oy <= ya <= oy + oh and ax0 < ox + ow and ox < ax1 and (inner is None or oh < inner[3]):
                inner = (ox, oy, ow, oh)
    if inner is not None and y0 >= inner[1] + inner[3]:
        return inner[1] + inner[3] - 1
    return y0


def cmd_insert_message(ed, a):
    """insert-message AFTER FROM TO "label" [--return|--self]: AFTER = message number or label (0 = first)."""
    d = ed.diagram(a.diagram)
    if d.row["DIAGRAM_TYPE"] != "InteractionDiagram":
        sys.exit("insert-message works on sequence diagrams")
    p = ed.p
    after, frm, to = _msg_no(ed, d, a.args[0]), a.args[1], a.args[2]
    label = a.args[3] if len(a.args) > 3 else ""
    life, msgs = _seq_parts(ed, d)
    lf, lt = ed.shape(d, frm), ed.shape(d, to)
    self_msg = lf.id == lt.id
    if after <= 0:
        y = (msgs[0][0] if msgs else ed.box(lf)[1] + 60)
    else:
        if after > len(msgs):
            sys.exit(f"only {len(msgs)} message(s)")
        y = max(pt[1] for pt in msgs[after - 1][2]) + SEQ_GAP
    delta = SEQ_GAP + (SELF_EXTRA if self_msg else 0)
    y0 = _room_after(ed, d, msgs[after - 1][2], y - 10) if after > 0 else y - 10
    _shift_seq(ed, d, y0, delta)
    bld = builder_for(ed, d)
    fields = {"sequenceNumber": ""}
    if self_msg:
        fields["type"] = Bare(3)
    fields["actionType"] = (Obj(p.new_id(), "Return", "ActionTypeReturn", {"_modelViews": None}) if a.ret
                            else bld.nested("ActionTypeCall", "Call"))
    rel = p.create_model("Message", label, parent=p.relationship_container("Message").id, fields=fields)
    for key, ls, direction in (("from", lf, 0), ("to", lt, 1)):
        end = bld.nested("MessageEnd", None, {"Direction": Bare(direction)})
        lm = p.models[ls.row["MODEL_ELEMENT_ID"]]
        end["EndModelElement"] = p.mref(lm.id)
        p._list_add(lm, "FromEndRelationships" if key == "from" else "ToEndRelationships",
                    Ref(p.address(rel.id) + "$" + end.id))
        rel.obj[key] = end
    cf_x, _ = center(ed, lf)
    ct_x, _ = center(ed, lt)
    af, at = _activation_at(ed, d, lf, y), _activation_at(ed, d, lt, y)
    x1, x2 = cf_x, ct_x
    if af is not None:
        rel.obj["fromActivation"] = Ref(af.row["COMPOSITE_MODEL_ELEMENT_ADDRESS"])
        bx = ed.box(af)
        x1 = bx[0] + bx[2] if ct_x >= cf_x else bx[0]
    if at is not None and not self_msg:
        rel.obj["toActivation"] = Ref(at.row["COMPOSITE_MODEL_ELEMENT_ADDRESS"])
        bx = ed.box(at)
        x2 = bx[0] if ct_x >= cf_x else bx[0] + bx[2]
    pts = ([(x1, y), (x1 + 32, y), (x1 + 32, y + SELF_EXTRA), (x1, y + SELF_EXTRA)] if self_msg
           else [(x1, y), (x2, y)])
    p.add_connector(d, rel, lf, lt, pts, shape_type="Message", snap=False)
    for s in p.shapes_of(d.id):  # inside an operand? -> list it there
        if s.row["SHAPE_TYPE"] == "InteractionOperand":
            x, yy, w, h = ed.box(s)
            if yy <= y <= yy + h and x <= min(x1, x2) and max(x1, x2) <= x + w:
                om = p.models.get(s.row["MODEL_ELEMENT_ID"])
                if om is not None:
                    p._list_add(om, "messages", p.mref(rel.id))
    _renumber(ed, d)
    print(f"inserted {'return ' if a.ret else ''}message {frm} -> {to} {label!r} after message {after}")


def cmd_wrap_fragment(ed, a):
    """wrap-fragment FIRST LAST OPERATOR [--guard TEXT]: put messages FIRST..LAST in alt/loop/opt/..."""
    import spec2vpp
    d = ed.diagram(a.diagram)
    if d.row["DIAGRAM_TYPE"] != "InteractionDiagram":
        sys.exit("wrap-fragment works on sequence diagrams")
    p = ed.p
    n1, n2, op = _msg_no(ed, d, a.args[0]), _msg_no(ed, d, a.args[1]), a.args[2]
    if op not in spec2vpp.FRAGMENT_OPS:
        sys.exit("operator: " + ", ".join(spec2vpp.FRAGMENT_OPS))
    life, msgs = _seq_parts(ed, d)
    if not (1 <= n1 <= n2 <= len(msgs)):
        sys.exit(f"messages are numbered 1..{len(msgs)}")
    _shift_seq(ed, d, msgs[n1 - 1][0] - 10, 30)      # room for the header
    life, msgs = _seq_parts(ed, d)
    last_bottom = max(pt[1] for pt in msgs[n2 - 1][2])
    _shift_seq(ed, d, _room_after(ed, d, msgs[n2 - 1][2], last_bottom + 10), 20)   # room below
    life, msgs = _seq_parts(ed, d)
    sel = msgs[n1 - 1:n2]
    lls = set()
    for y, c, pts in sel:
        for k in ("_fromShape", "_toShape"):
            sid = c.obj[k].last
            if sid in life:
                lls.add(sid)
    bxs = [ed.box(life[s]) for s in lls]
    x0, x1 = min(b[0] for b in bxs) - 20, max(b[0] + b[2] for b in bxs) + 20
    y0 = sel[0][0] - 30
    y1 = max(pt[1] for pt in sel[-1][2]) + 20
    frame = d.obj.get("_rootFrame")
    bld = builder_for(ed, d)
    cf = p.create_model("CombinedFragment", "CombinedFragment", parent=frame.last if isinstance(frame, Ref) else None,
                        fields={"interactionOperator": Bare(65 + spec2vpp.FRAGMENT_OPS.index(op))})
    cf.obj["coveredLifeLines"] = [p.mref(life[s].row["MODEL_ELEMENT_ID"]) for s in lls]
    sh = p.add_shape(d, cf, "CombinedFragment", x0, y0, x1 - x0, y1 - y0)
    om = p.create_model("InteractionOperand", "Operand", parent=cf.id)
    om.obj["guard"] = bld.nested("InteractionConstraint", "InteractionConstraint", {"constraint": a.guard or ""})
    om.obj["messages"] = [p.mref(c.row["MODEL_ELEMENT_ID"]) for y, c, pts in sel]
    so = p.add_shape(d, om, "InteractionOperand", x0, y0, x1 - x0, y1 - y0)
    # fragments go to the back so lifelines and messages stay clickable
    for s in (sh, so):
        ref = [r for r in d.obj["Child"] if isinstance(r, Ref) and r.last == s.id]
        d.obj["Child"] = [r for r in d.obj["Child"] if not (isinstance(r, Ref) and r.last == s.id)] + ref
    d.touch()
    print(f"wrapped messages {n1}..{n2} in {op}" + (f" [{a.guard}]" if a.guard else ""))


# ====================================================================== undo
def undo_dir(path):
    h = hashlib.sha1(os.path.abspath(path).lower().encode()).hexdigest()[:12]
    return os.path.join(tempfile.gettempdir(), "vpp_undo", h)


def snapshot(path, keep=30):
    if not os.path.exists(path):
        return
    dd = undo_dir(path)
    os.makedirs(dd, exist_ok=True)
    shutil.copyfile(path, os.path.join(dd, f"{time.time_ns()}.vpp"))
    for old in sorted(glob.glob(os.path.join(dd, "*.vpp")))[:-keep]:
        os.remove(old)


def undo(path):
    snaps = sorted(glob.glob(os.path.join(undo_dir(path), "*.vpp")))
    if not snaps:
        sys.exit("nothing to undo")
    shutil.copyfile(snaps[-1], path)
    os.remove(snaps[-1])
    t = time.strftime("%H:%M:%S", time.localtime(int(os.path.basename(snaps[-1])[:-4]) / 1e9))
    print(f"restored the state from before the edit at {t} ({len(snaps) - 1} more undo step(s))")


def history(path):
    snaps = sorted(glob.glob(os.path.join(undo_dir(path), "*.vpp")))
    for s in snaps:
        print(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(os.path.basename(s)[:-4]) / 1e9)))
    print(f"{len(snaps)} undo step(s)")


# ====================================================================== registry
# name -> (handler(editor, args), read_only, minimum positional args)
# ====================================================================== activity diagrams
ACT_KIND = {"DecisionNode": "decision", "MergeNode": "merge", "ForkNode": "fork", "JoinNode": "join",
            "InitialNode": "initial", "ActivityFinalNode": "final", "FlowFinalNode": "final"}
SWIM = ("ActivitySwimlane2", "ActivitySwimlane2Compartment", "ActivityPartitionHeader")


def reroute_activity(ed, d, quiet=False):
    """Route every control flow again with the activity converter's router (down the page,
    decisions leave from their side corners, loops go round the right)."""
    import puml_activity as pa
    shapes = ed.p.shapes_of(d.id)
    nodes = {s.id: s for s in shapes if "_points" not in s.obj.fields
             and s.row["SHAPE_TYPE"] not in SWIM and s.row["SHAPE_TYPE"] != "NOTE"}
    boxes = {sid: ed.box(s) for sid, s in nodes.items()}
    kinds = {sid: ACT_KIND.get(s.row["SHAPE_TYPE"], "action") for sid, s in nodes.items()}
    rails, n = [], 0
    avoid, taken = list(boxes.values()), []   # guard labels: off the nodes and off each other
    for s in shapes:
        if s.row["SHAPE_TYPE"] not in ("ControlFlow", "ActivityObjectFlow"):
            continue
        f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
        if not (isinstance(f, Ref) and isinstance(t, Ref)) or f.last not in boxes or t.last not in boxes:
            continue
        f, t = f.last, t.last
        pts = pa.route(boxes[f], boxes[t], kinds[f], kinds[t])
        others = [b for k, b in boxes.items() if k not in (f, t)]
        if pa.blocked(pts, others):
            pts = pa.detour(boxes[f], boxes[t], kinds[f], pts, others)
        if len(pts) == 4 and pts[1][0] == pts[2][0]:   # keep side-by-side vertical runs apart
            x, lo, hi = pts[1][0], min(pts[1][1], pts[2][1]), max(pts[1][1], pts[2][1])
            while any(abs(x - rx) < 30 and lo < rhi and hi > rlo for rx, rlo, rhi in rails):
                x += 40   # room for a guard label between neighbouring runs
            pts[1][0] = pts[2][0] = x
            rails.append((x, lo, hi))
        ed.set_points(s, nodes[f], nodes[t], [tuple(p) for p in pts], avoid, taken)
        n += 1
    for s in shapes:   # note anchors: straight to the nearest side
        if s.row["SHAPE_TYPE"] == "Anchor":
            f, t = s.obj["_fromShape"].last, s.obj["_toShape"].last
            if f in ed.p.shapes and t in ed.p.shapes:
                (ax, ay, aw, ah), (bx, by, bw, bh) = ed.box(ed.p.shapes[f]), ed.box(ed.p.shapes[t])
                left = ax + aw / 2 < bx + bw / 2
                ed.set_points(s, ed.p.shapes[f], ed.p.shapes[t],
                              [(ax + aw if left else ax, ay + ah / 2), (bx if left else bx + bw, by + bh / 2)])
    if not quiet:
        print(f"re-routed {n} flow(s)")


def cmd_fit_lanes(ed, a):
    """fit-lanes [--gap PAD]: shrink every swimlane to its content (PAD px each side, default 30),
    close the gaps between lanes and fit the height. Notes over a lane move with it."""
    d = ed.diagram(a.diagram)
    pad = int(a.gap) if a.gap is not None else 30
    p = ed.p
    shapes = p.shapes_of(d.id)
    for sw in [s for s in shapes if s.row["SHAPE_TYPE"] == "ActivitySwimlane2"]:
        comps = [p.shapes[i] for i in sw.obj.get("compartmentIds") or [] if i in p.shapes]
        hdrs = [p.shapes[i] for i in sw.obj.get("verticalPartitionIds") or [] if i in p.shapes]
        sx, sy = p.abs_pos(sw)
        loose = [s for s in shapes if "_points" not in s.obj.fields and s.row["SHAPE_TYPE"] not in SWIM
                 and s.row["PARENT_ID"] not in {c.id for c in comps}]
        x, bottom = 0, 0
        for hdr, comp in zip(hdrs, comps):
            old = ed.box(comp)
            kids = [k for k in shapes if k.row["PARENT_ID"] == comp.id and "_points" not in k.obj.fields]
            for k in kids:   # a node drawn outside its own lane (PlantUML does that) goes back in
                kx, kw = int(k.obj["x"]), int(k.obj["width"])
                if kx < 0 or kx + kw > old[2]:
                    k.obj["x"] = Bare(min(max(kx, 0), max(old[2] - kw, 0)))
                    k.touch()
            caption = 7 * len(ed.ename(hdr)) + 24
            if kids:
                lo = min(int(k.obj["x"]) for k in kids)
                hi = max(int(k.obj["x"]) + int(k.obj["width"]) for k in kids)
                shift = pad - lo
                width = max(hi - lo + 2 * pad, caption)
                shift += (width - (hi - lo + 2 * pad)) // 2
                for k in kids:
                    k.obj["x"] = Bare(int(k.obj["x"]) + shift)
                    k.touch()
                bottom = max(bottom, max(int(k.obj["y"]) + int(k.obj["height"]) for k in kids))
            else:
                shift, width = 0, max(caption, 160)
            dx = (sx + x) - old[0] + shift   # how far this lane's content moved on the page
            for s in loose:                  # notes etc. drawn over this lane follow it
                bx, by, bw, bh = ed.box(s)
                if old[0] <= bx + bw / 2 <= old[0] + old[2]:
                    set_abs(ed, s, bx + dx, by)
            for sh in (hdr, comp):
                sh.obj["x"], sh.obj["width"] = Bare(x), Bare(width)
                cap = sh.obj.get("_captionUIModel")
                if isinstance(cap, list):
                    attrs_set(cap, "width", Bare(width + 1))
                sh.touch()
            x += width
        hh = int(hdrs[0].obj["height"]) if hdrs else 30
        for comp in comps:
            comp.obj["height"] = Bare(bottom + pad)
            cap = comp.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "height", Bare(bottom + pad))
            comp.touch()
        sw.obj["width"], sw.obj["height"] = Bare(x), Bare(hh + bottom + pad)
        cap = sw.obj.get("_captionUIModel")
        if isinstance(cap, list):
            attrs_set(cap, "width", Bare(x + 1))
        sw.touch()
        print(f"fitted {len(comps)} lane(s): {x} x {hh + bottom + pad}")
    ed.reroute(d)


def cmd_decision_text(ed, a):
    """decision-text: put each decision's question inside its diamond (diamond grows to fit,
    same centre), then re-route. Run fit-lanes after if lanes got tight."""
    d = ed.diagram(a.diagram)
    n = 0
    for sh in ed.p.shapes_of(d.id):
        m = ed.p.models.get(sh.row["MODEL_ELEMENT_ID"]) if sh.obj.type == "DecisionNode" else None
        if not (m and m.obj.name):
            continue
        tw, th = int(len(m.obj.name) * 6.2) + 4, 15
        w, h = max(60, int(tw * 1.45)), 44
        cx, cy = center(ed, sh)
        sh.obj["width"], sh.obj["height"] = Bare(w), Bare(h)
        set_abs(ed, sh, cx - w / 2, cy - h / 2)
        cap = sh.obj["_captionUIModel"]
        for k, v in (("x", (w - tw) // 2), ("y", (h - th) // 2), ("width", tw), ("height", th)):
            attrs_set(cap, k, Bare(int(v)))
        sh.touch()
        n += 1
    print(f"{n} decision(s): text inside")
    ed.reroute(d)


COMMANDS = {
    "decision-text": (cmd_decision_text, False, 0),
    "fit-lanes": (cmd_fit_lanes, False, 0),
    "align": (cmd_align, False, 2),
    "distribute": (cmd_distribute, False, 3),
    "swap": (cmd_swap, False, 2),
    "route": (cmd_route, False, 2),
    "label-pos": (cmd_label_pos, False, 4),
    "add-relation": (cmd_add_relation, False, 2),
    "delete-relation": (cmd_delete_relation, False, 2),
    "reverse": (cmd_reverse, False, 2),
    "set-kind": (cmd_set_kind, False, 3),
    "set-end": (cmd_set_end, False, 3),
    "add-note": (cmd_add_note, False, 1),
    "add-class": (cmd_add_class, False, 1),
    "edit-member": (cmd_edit_member, False, 3),
    "reorder-members": (cmd_reorder_members, False, 2),
    "rename-diagram": (cmd_rename_diagram, False, 2),
    "duplicate-diagram": (cmd_duplicate_diagram, False, 2),
    "copy-diagram": (cmd_copy_diagram, True, 2),      # writes the OTHER file
    "export-puml": (cmd_export_puml, True, 0),
    "sync": (cmd_sync, False, 1),
    "insert-message": (cmd_insert_message, False, 3),
    "wrap-fragment": (cmd_wrap_fragment, False, 3),
}

HELP = """
layout helpers
  align   top|bottom|left|right|middle|center REF NAME ...   line shapes up with the first one
  distribute h|v NAME NAME NAME ... [--gap N]                 even spacing (keeps the two ends, or --gap)
  swap    A B                                                 swap two shapes' positions
  route   A B --from SIDE --to SIDE [--mid N] [--kind K]      force one line's sides (top/bottom/left/right)
  label-pos A B DX DY [--kind K]                              move a line's label

relationships (A, B = element names; --kind picks one when two elements have several)
  add-relation A B --kind association|aggregation|composition|generalization|realization|dependency
               [--label T] [--mult M_A M_B] [--role R_A R_B] [--stereotype S]
               (aggregation/composition: A is the whole; generalization/realization: A extends/implements B)
  delete-relation A B [--kind K]
  reverse A B [--kind K]                                      flip the direction
  set-kind A B NEWKIND [--kind OLD]                            association <-> aggregation <-> composition (A = whole);
                                                              other changes re-create the line
  set-end A B AT [--mult M] [--role R] [--navigable yes|no]   one association end ('-' clears)

notes, classes, members
  add-note "TEXT" [--on NAME ...] [--at X Y]                  '\\n' for new lines; anchored to --on elements
  add-class NAME [--kind class|abstract|interface|enum] [--in PACKAGE] [--at X Y] [--stereotype S]
            [--member "- id : int" --member "+ run() : void" ...]   (copies the look of a same-stereotype class)
  edit-member CLASS MEMBER "NEW TEXT"                         replace one member in place
  reorder-members CLASS NAME NAME ...                         those first, the rest after

diagrams
  rename-diagram OLD NEW
  duplicate-diagram NAME NEW                                  second view of the same model elements
  copy-diagram NAME OTHER.vpp [--as NEW]                      into another project (fresh ids)
  export-puml [OUT.puml] [-d D]                               class / package / use case diagram -> PlantUML
  sync FILE.puml [-d D] [--dry-run] [--keep-removed]          apply puml changes, keep the layout

activity diagrams
  fit-lanes [--gap PAD]                                       shrink swimlanes to their content (move nodes first)
  decision-text                                               question text inside the decision diamonds

sequence diagrams
  insert-message AFTER FROM TO ["label"] [--return]           AFTER = message number or label (0 = first);
                                                              FROM = TO makes a self message
  wrap-fragment FIRST LAST alt|opt|loop|par|break|critical|... [--guard TEXT]   (numbers or labels)

undo
  undo                                                        restore the state before the last edit
  history                                                     list undo steps (kept: last 30 edits)
"""
