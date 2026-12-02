"""PlantUML class diagram details that the SVG does not carry reliably.

graph_spec() (puml2spec) gives boxes, packages and link routes from the SVG; this module
re-reads the *source* to get, per class: kind, abstract, stereotypes, structured members
(visibility, static, abstract, types, parameters, defaults), enum literals, colours; and per
relationship: exact kind, direction, multiplicities, role names, aggregation, navigability.
It then sizes every class for VP's renderer and scales the whole layout so nothing overlaps.
"""
import re

VIS = {"+": "public", "-": "private", "#": "protected", "~": "package"}
DECL = re.compile(
    r"^\s*(abstract\s+class|abstract|class|interface|enum|annotation|entity|struct|protocol|exception|metaclass)"
    r"\s+(\"[^\"]+\"|[\w.$]+)(?:\s+as\s+(\"[^\"]+\"|[\w.$]+))?(.*)$")
MODS = re.compile(r"\{(static|classifier|abstract)\}\s*")


def unq(s):
    return s[1:-1] if s and s[0] == '"' and s[-1] == '"' else s


def split_top(s, sep=","):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "(<[{":
            depth += 1
        elif ch in ")>]}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur)
    return [x.strip() for x in out if x.strip()]


def name_type(s):
    """'name : Type' or 'Type name' -> (name, type)."""
    if ":" in s:
        n, t = s.split(":", 1)
        return n.strip(), t.strip()
    parts = s.rsplit(None, 1)
    if len(parts) == 2 and re.match(r"^[\w$]+$", parts[1]):
        return parts[1], parts[0]
    return s.strip(), ""


def parse_member(line):
    """One member line -> dict (attribute or operation), or None for separators/blank."""
    s = line.strip()
    if not s or re.match(r"^(--|\.\.|==|__)", s) or s.startswith("'"):
        return None
    mods = set()
    vis = None
    while True:
        m = MODS.match(s)
        if m:
            mods.add(m.group(1))
            s = s[m.end():]
            continue
        if s and s[0] in VIS and vis is None and len(s) > 1 and s[1] != "-":
            vis = VIS[s[0]]
            s = s[1:].lstrip()
            continue
        break
    static = "static" in mods or "classifier" in mods
    out = {"visibility": vis, "static": static}
    if "(" in s:
        name, rest = s.split("(", 1)
        depth, i = 1, 0
        while i < len(rest) and depth:
            depth += {"(": 1, ")": -1}.get(rest[i], 0)
            i += 1
        params_s, tail = rest[:i - 1], rest[i:]
        ret = tail.split(":", 1)[1].strip() if ":" in tail else ""
        name = name.strip()
        if not ret and " " in name:  # java style "void run()"
            ret, name = name.rsplit(None, 1)
        params = []
        for p in split_top(params_s):
            pn, pt = name_type(p)
            params.append({"name": pn, "type": pt})
        out.update(kind="operation", name=name, params=params, type=ret, abstract="abstract" in mods)
    else:
        default = None
        if "=" in s:
            s, default = s.split("=", 1)
            default = default.strip()
        n, t = name_type(s)
        out.update(kind="attribute", name=n, type=t, default=default)
    return out


def member_text(m):
    """How VP will print it (for sizing)."""
    sym = {"public": "+", "private": "-", "protected": "#", "package": "~"}.get(m.get("visibility"), "")
    if m["kind"] == "operation":
        ps = ", ".join(f"{p['name']} : {p['type']}" if p["type"] else p["name"] for p in m["params"])
        return f"{sym}{m['name']}({ps})" + (f" : {m['type']}" if m["type"] else "")
    return f"{sym}{m['name']}" + (f" : {m['type']}" if m["type"] else "") + \
        (f" = {m['default']}" if m.get("default") else "")


def parse_decls(src):
    """line index -> class declaration info (members parsed from the { } body)."""
    lines = src.splitlines()
    decls = {}
    i = 0
    while i < len(lines):
        m = DECL.match(lines[i])
        if not m:
            i += 1
            continue
        kw, name, alias, rest = m.group(1), unq(m.group(2)), m.group(3), m.group(4)
        d = {"line": i, "keyword": kw, "name": name, "alias": unq(alias) if alias else None,
             "abstract": kw.startswith("abstract"), "stereotypes": re.findall(r"<<\s*([^>]+?)\s*>>", rest),
             "members": [], "literals": []}
        kind = {"interface": "interface", "enum": "enum"}.get(kw, "class")
        d["kind"] = kind
        if d["abstract"] and "abstract" in d["stereotypes"]:
            d["stereotypes"].remove("abstract")
        color = re.search(r"(#[0-9A-Fa-f]{6}|#[A-Za-z]+)\b", rest.split("{")[0])
        if color:
            d["color"] = color.group(1)
        body = []
        if "{" in rest and "}" not in rest.split("{", 1)[1]:
            j = i + 1
            while j < len(lines) and lines[j].strip() != "}":
                body.append(lines[j])
                j += 1
            i = j
        for ln in body:
            if kind == "enum":
                s = ln.strip()
                if s and not s.startswith("'") and not re.match(r"^(--|\.\.|==|__)", s):
                    if "(" in s or ":" in s:
                        mm = parse_member(s)
                        if mm and mm["kind"] == "operation":
                            d["members"].append(mm)
                            continue
                    d["literals"] += [x.strip() for x in s.rstrip(";").split(",") if x.strip()]
                continue
            mm = parse_member(ln)
            if mm:
                d["members"].append(mm)
        decls[d["line"]] = d
        i += 1
    return decls


def stereotype_colors(src):
    """skinparam class { BackgroundColor<<x>> #hex } -> {x: {'bg':..., 'border':...}}"""
    out = {}
    for m in re.finditer(r"(Background|Border)Color\s*<<\s*(\w+)\s*>>\s*(#[0-9A-Fa-f]{6})", src):
        out.setdefault(m.group(2), {})["bg" if m.group(1) == "Background" else "border"] = m.group(3)
    return out


# relationship lines --------------------------------------------------------
ENDS_L = ["<|", "<", "*", "o", "#", "x", "}", "+", "^"]
ENDS_R = ["|>", ">", "*", "o", "#", "x", "{", "+", "^"]
REL = re.compile(r'^\s*("[^"]+"|[\w.$]+)\s*(?:"([^"]*)")?\s*(\S*?[-.]\S*?)\s*(?:"([^"]*)")?\s*("[^"]+"|[\w.$]+)\s*(?::\s*(.*))?$')


def parse_arrow(tok):
    """'<|--', '*--', '..>', '-[hidden]-', 'o-up->' ... -> (left_end, right_end, dashed, hidden) or None."""
    hidden = "hidden" in tok
    core = re.sub(r"\[[^\]]*\]", "", tok)
    core = re.sub(r"(up|down|left|right|u|d|l|r)(?=[-.])", "", core)
    left = next((e for e in ENDS_L if core.startswith(e)), "")
    right = next((e for e in ENDS_R if core.endswith(e) and len(core) > len(left) + len(e) - 1), "")
    mid = core[len(left):len(core) - len(right)] if right else core[len(left):]
    if not mid or not re.fullmatch(r"[-.]+", mid):
        return None
    return left, right, "." in mid, hidden


def parse_relations(src):
    out = []
    for i, ln in enumerate(src.splitlines()):
        s = ln.strip()
        if not s or s.startswith("'") or DECL.match(ln) or s.startswith(("note", "skinparam", "hide", "show", "set ")):
            continue
        m = REL.match(s)
        if not m:
            continue
        arrow = parse_arrow(m.group(3))
        if not arrow:
            continue
        left, right, dashed, hidden = arrow
        out.append({"line": i, "a": unq(m.group(1)), "a_label": m.group(2), "left": left, "right": right,
                    "dashed": dashed, "hidden": hidden, "b_label": m.group(4), "b": unq(m.group(5)),
                    "label": (m.group(6) or "").strip()})
    return out


def end_label(s):
    """'prerequisites 0..*' -> (role, multiplicity)."""
    if not s:
        return None, None
    s = s.strip()
    m = re.match(r"^(.*?)\s*((?:\d+|\*|n)(?:\.\.(?:\d+|\*|n))?)$", s)
    if m:
        return (m.group(1).strip() or None), m.group(2)
    return s, None


def relation_edge(r):
    """-> spec edge skeleton (kind, from/to names, ends). VP storage order for gen/realization."""
    L, R = r["left"], r["right"]
    a_role, a_mult = end_label(r["a_label"])
    b_role, b_mult = end_label(r["b_label"])
    label = r["label"]
    st = re.findall(r"<<\s*([^>]+?)\s*>>|«([^»]+)»", label)
    st = [x or y for x, y in st]
    label = re.sub(r"<<[^>]*>>|«[^»]*»", "", label).strip()
    label = re.sub(r"^[<>]\s*|\s*[<>]$", "", label).strip()  # reading-direction arrows
    e = {"label": label or None, "stereotype": st[0] if st else None}
    if "|" in L or "|" in R or "^" in (L, R):
        parent_left = "|" in L or L == "^"
        par, chi = (r["a"], r["b"]) if parent_left else (r["b"], r["a"])
        e.update(kind="realization" if r["dashed"] else "generalization", from_name=par, to_name=chi)
        return e
    if r["dashed"] and L not in ("*", "o") and R not in ("*", "o"):
        # dependency: client -> supplier (arrow side)
        if L == "<" and R != ">":
            e.update(kind="dependency", from_name=r["b"], to_name=r["a"])
        else:
            e.update(kind="dependency", from_name=r["a"], to_name=r["b"])
        return e
    agg = {"*": "composite", "o": "shared"}
    e.update(kind="association", from_name=r["a"], to_name=r["b"],
             from_end={"role": a_role, "multiplicity": a_mult, "aggregation": agg.get(L),
                       "navigable": None},
             to_end={"role": b_role, "multiplicity": b_mult, "aggregation": agg.get(R), "navigable": None})
    if R == ">" and L != "<":
        e["to_end"]["navigable"] = True
        e["from_end"]["navigable"] = False
    elif L == "<" and R != ">":
        e["from_end"]["navigable"] = True
        e["to_end"]["navigable"] = False
    if r["dashed"]:
        e["dashed"] = True
    return e


# sizing ------------------------------------------------------------------
CHAR_W = 6.6     # VP Dialog 11pt, average
LINE_H = 16


def vp_class_size(n):
    title = [n["name"]] + [f"<<{s}>>" for s in n.get("stereotypes", [])]
    if n["kind"] == "interface":
        title.append("<<Interface>>")
    if n["kind"] == "enum":
        title.append("<<enumeration>>")
    rows_a = [member_text(m) for m in n.get("attributes", [])] + n.get("literals", [])
    rows_o = [member_text(m) for m in n.get("operations", [])]
    longest = max([len(t) * 7.2 + 30 for t in title] + [len(t) * CHAR_W + 22 for t in rows_a + rows_o] + [80])
    h = 12 + LINE_H * len(title) + 8
    for rows in (rows_a, rows_o):
        if rows:
            h += LINE_H * len(rows) + 8
    return round(longest), round(max(h, 40))


# enrich a graph spec ------------------------------------------------------------
def enrich(spec, src, svg, offset, link_meta):
    """spec: output of graph_spec for a class diagram (nodes keep '_ent' = svg entity id, '_line').
    link_meta: [(link svg attrs, route points)] in svg order."""
    decls = parse_decls(src)
    colors = stereotype_colors(src)
    nodes = spec["nodes"]
    by_name = {}
    for n in nodes:
        d = decls.get(n.get("_line", -1))
        if d is None or n["kind"] in ("package", "system", "note"):
            continue
        n["kind"] = d["kind"]
        n["name"] = d["name"].split(".")[-1] if d["kind"] != "package" else d["name"]
        if d["abstract"]:
            n["abstract"] = True
        else:
            n.pop("abstract", None)
        sts = [s for s in d["stereotypes"] if s.lower() not in ("interface", "enum", "enumeration")]
        if sts:
            n["stereotypes"] = sts
        else:
            n.pop("stereotypes", None)
        n["attributes"] = [m for m in d["members"] if m["kind"] == "attribute"]
        n["operations"] = [m for m in d["members"] if m["kind"] == "operation"]
        if d["literals"]:
            n["literals"] = d["literals"]
        col = d.get("color") or next((colors[s]["bg"] for s in sts if s in colors and "bg" in colors[s]), None)
        if col:
            n["color"] = col
        bcol = next((colors[s]["border"] for s in sts if s in colors and "border" in colors[s]), None)
        if bcol:
            n["border"] = bcol
        for key in (d["name"], d["alias"], d["name"].split(".")[-1]):
            if key:
                by_name.setdefault(key, n)

    # relationships: source order <-> svg link order, matched by endpoint pair
    rels = [r for r in parse_relations(src) if not r["hidden"]]
    ent_of = {n["id"]: n for n in nodes}
    used = set()
    edges = [e for e in spec["edges"] if e["kind"] == "anchor"]
    for r in rels:
        na, nb = by_name.get(r["a"]) or by_name.get(r["a"].split(".")[-1]), \
            by_name.get(r["b"]) or by_name.get(r["b"].split(".")[-1])
        if na is None or nb is None:
            continue
        pair = {na["id"], nb["id"]}
        k = next((k for k, (a, pts) in enumerate(link_meta)
                  if k not in used and {a.get("data-entity-1"), a.get("data-entity-2")} == pair), None)
        if k is None:
            continue
        used.add(k)
        meta, pts = link_meta[k]
        e = relation_edge(r)
        frm, to = by_name.get(e.pop("from_name")), by_name.get(e.pop("to_name"))
        frm = frm or ent_of.get(meta.get("data-entity-1"))
        to = to or ent_of.get(meta.get("data-entity-2"))
        pts = [list(p) for p in pts]
        if frm is not to and len(pts) >= 2:
            # path runs entity-1 -> entity-2; orient it from -> to
            if meta.get("data-entity-1") != frm["id"]:
                pts = pts[::-1]
        e["from"], e["to"], e["points"] = frm["id"], to["id"], pts
        edges.append({k2: v for k2, v in e.items() if v is not None})
    spec["edges"] = edges
    for n in nodes:
        n.pop("_line", None)
    fit_layout(spec)
    route_orthogonal(spec)
    return spec


def fit_layout(spec):
    """Grow class boxes to what VP needs; scale the whole layout uniformly so they still fit."""
    nodes = spec["nodes"]
    need = {}
    s = 1.0
    for n in nodes:
        if n["kind"] in ("class", "interface", "enum"):
            w, h = vp_class_size(n)
            need[n["id"]] = (w, h)
            s = max(s, w / max(n["w"], 1), h / max(n["h"], 1))
    s = min(s, 1.8)
    if s > 1.0:
        for n in nodes:
            n["x"], n["y"], n["w"], n["h"] = (round(v * s) for v in (n["x"], n["y"], n["w"], n["h"]))
        for e in spec["edges"]:
            e["points"] = [[round(x * s), round(y * s)] for x, y in e["points"]]
    boxes = {}
    for n in nodes:
        if n["id"] in need:
            # VP-sized box centred where PlantUML's (scaled) box was
            w, h = need[n["id"]]
            n["x"] += (n["w"] - w) // 2
            n["y"] += (n["h"] - h) // 2
            n["w"], n["h"] = w, h
        boxes[n["id"]] = (n["x"], n["y"], n["w"], n["h"])
    for e in spec["edges"]:
        pts = e["points"]
        if len(pts) < 2:
            continue
        if e["from"] in boxes:
            e["points"] = reattach(pts, boxes[e["from"]])
        if e["to"] in boxes:
            e["points"] = reattach(e["points"][::-1], boxes[e["to"]])[::-1]
    spec["diagram"]["scale"] = round(s, 3)


def reattach(pts, box):
    """Move pts[0] onto box's border, keeping the first segment axis-parallel when it was."""
    x, y, w, h = box
    (px, py), (qx, qy) = pts[0], pts[1]
    cx = lambda v: min(max(v, x + 4), x + w - 4)  # noqa: E731
    cy = lambda v: min(max(v, y + 4), y + h - 4)  # noqa: E731
    rest = [list(p) for p in pts[1:]]
    if abs(px - qx) < 1.5 and abs(py - qy) >= 1.5:      # vertical first segment
        ny = y if qy < y + h / 2 else y + h
        nx = cx(px)
        if nx == px:
            return [[round(px), round(ny)]] + rest
        return [[round(nx), round(ny)], [round(nx), round(qy)]] + rest
    if abs(py - qy) < 1.5 and abs(px - qx) >= 1.5:      # horizontal first segment
        nx = x if qx < x + w / 2 else x + w
        ny = cy(py)
        if ny == py:
            return [[round(nx), round(py)]] + rest
        return [[round(nx), round(ny)], [round(qx), round(ny)]] + rest
    # oblique: aim from the box centre towards the next point, exit on the border
    ccx, ccy = x + w / 2, y + h / 2
    dx, dy = qx - ccx, qy - ccy
    if dx == 0 and dy == 0:
        return [list(pts[0])] + rest
    t = min((w / 2) / abs(dx) if dx else 1e9, (h / 2) / abs(dy) if dy else 1e9)
    return [[round(ccx + dx * t), round(ccy + dy * t)]] + rest


# orthogonal routing ------------------------------------------------------------
def _crosses(a, b, box, pad=3):
    x, y, w, h = box
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    return x0 < x + w - pad and x1 > x + pad and y0 < y + h - pad and y1 > y + pad


def _side_point(box, side, t=0.5):
    x, y, w, h = box
    return {"top": (x + w * t, y), "bottom": (x + w * t, y + h),
            "left": (x, y + h * t), "right": (x + w, y + h * t)}[side]


def _path(kind, p, q, mid=None):
    """kind: 'V' straight vertical, 'H' straight horizontal, 'VH' (leave vertical, arrive horizontal),
    'HV', 'VV' (Z, vertical ends), 'HH' (Z, horizontal ends)."""
    (px, py), (qx, qy) = p, q
    if kind in ("V", "H"):
        return [p, q]
    if kind == "VH":
        return [p, (px, qy), q]
    if kind == "HV":
        return [p, (qx, py), q]
    if kind == "VV":
        m = (py + qy) / 2 if mid is None else mid
        return [p, (px, m), (qx, m), q]
    m = (px + qx) / 2 if mid is None else mid
    return [p, (m, py), (m, qy), q]


def route_orthogonal(spec):
    nodes = {n["id"]: n for n in spec["nodes"]}
    box = {k: (n["x"], n["y"], n["w"], n["h"]) for k, n in nodes.items()}
    solid = [b for k, b in box.items() if nodes[k]["kind"] not in ("package", "system")]
    plans = []
    cand_of = {}
    for e in spec["edges"]:
        if e["from"] not in box or e["to"] not in box:
            plans.append(None)
            continue
        s, t = box[e["from"]], box[e["to"]]
        if e["from"] == e["to"]:
            plans.append(("self", None, None))
            continue
        sx, sy, sw, sh = s
        tx, ty, tw, th = t
        scx, scy, tcx, tcy = sx + sw / 2, sy + sh / 2, tx + tw / 2, ty + th / 2
        below = ty >= sy + sh - 1
        above = ty + th <= sy + 1
        right = tx >= sx + sw - 1
        left = tx + tw <= sx + 1
        vs = "bottom" if tcy > scy else "top"
        vt = "top" if tcy > scy else "bottom"
        hs = "right" if tcx > scx else "left"
        ht = "left" if tcx > scx else "right"
        cands = []
        ox0, ox1 = max(sx, tx), min(sx + sw, tx + tw)
        oy0, oy1 = max(sy, ty), min(sy + sh, ty + th)
        if ox1 - ox0 > 16 and (below or above):
            cands.append(("V", vs, vt))
        if oy1 - oy0 > 16 and (left or right):
            cands.append(("H", hs, ht))
        others = [b for b in solid if b not in (s, t)]
        if below or above:
            p0, q0 = _side_point(s, vs), _side_point(t, vt)
            lo, hi = sorted((p0[1], q0[1]))
            mids = {(lo + hi) / 2} | {v for b in others for v in (b[1] - 12, b[1] + b[3] + 12) if lo + 10 < v < hi - 10}
            cands += [("VV", vs, vt, m) for m in mids]
        if left or right:
            p0, q0 = _side_point(s, hs), _side_point(t, ht)
            lo, hi = sorted((p0[0], q0[0]))
            mids = {(lo + hi) / 2} | {v for b in others for v in (b[0] - 12, b[0] + b[2] + 12) if lo + 10 < v < hi - 10}
            cands += [("HH", hs, ht, m) for m in mids]
        cands += [("VH", vs, ht), ("HV", hs, vt)]
        for k in range(4):  # U-shaped detours round the outside
            d = 18 + 22 * k
            cands += [("VV", "top", "top", min(sy, ty) - d), ("VV", "bottom", "bottom", max(sy + sh, ty + th) + d),
                      ("HH", "left", "left", min(sx, tx) - d), ("HH", "right", "right", max(sx + sw, tx + tw) + d)]
        cands = [c if len(c) == 4 else c + (None,) for c in cands]

        def score(c):
            kind, a, b, mid = c
            p, q = _side_point(s, a), _side_point(t, b)
            if kind == "V":
                xm = (ox0 + ox1) / 2
                p, q = (xm, p[1]), (xm, q[1])
            elif kind == "H":
                ym = (oy0 + oy1) / 2
                p, q = (p[0], ym), (q[0], ym)
            pts = _path(kind, p, q, mid)
            # must not run back through its own boxes
            bad = sum(_crosses(u, v, s, 4) or _crosses(u, v, t, 4) for u, v in zip(pts[1:-1], pts[2:-1])) if len(pts) > 3 else 0
            if kind == "VH" and not ((vs == "bottom" and q[1] > sy + sh) or (vs == "top" and q[1] < sy)):
                bad += 1
            if kind == "HV" and not ((hs == "right" and q[0] > sx + sw) or (hs == "left" and q[0] < sx)):
                bad += 1
            hits = sum(_crosses(u, v, b) for u, v in zip(pts, pts[1:]) for b in others)
            length = sum(abs(u[0] - v[0]) + abs(u[1] - v[1]) for u, v in zip(pts, pts[1:]))
            pref = {"V": 0, "H": 0, "VH": 40, "HV": 40, "VV": 60, "HH": 60}[kind] + (150 if a == b else 0)
            if mid is not None:
                pref += abs(mid - ((p[1] + q[1]) / 2 if kind == "VV" else (p[0] + q[0]) / 2)) * 0.3
            return 20000 * bad + 8000 * hits + length + pref
        cand_of[len(plans)] = cands
        plans.append(min(cands, key=score))

    # spread the ports along each side
    ports = {}
    for i, (e, pl) in enumerate(zip(spec["edges"], plans)):
        if pl is None or pl[0] == "self":
            continue
        kind, a, b, _ = pl
        for end, node, side, other in (("s", e["from"], a, e["to"]), ("t", e["to"], b, e["from"])):
            o = box[other]
            key_pos = o[0] + o[2] / 2 if side in ("top", "bottom") else o[1] + o[3] / 2
            ports.setdefault((node, side), []).append((key_pos, i, end))
    where = {}
    for (node, side), lst in ports.items():
        lst.sort()
        n = len(lst)
        for k, (_, i, end) in enumerate(lst):
            where[(i, end)] = _side_point(box[node], side, 0.5 if n == 1 else 0.15 + 0.7 * k / (n - 1))
    placed = []  # segments already drawn: lines must not lie on top of each other

    def _overlaps(u, v):
        for a, b in placed:
            if abs(u[1] - v[1]) < 1 and abs(a[1] - b[1]) < 1 and abs(u[1] - a[1]) <= 6:
                lo = max(min(u[0], v[0]), min(a[0], b[0]))
                hi = min(max(u[0], v[0]), max(a[0], b[0]))
            elif abs(u[0] - v[0]) < 1 and abs(a[0] - b[0]) < 1 and abs(u[0] - a[0]) <= 6:
                lo = max(min(u[1], v[1]), min(a[1], b[1]))
                hi = min(max(u[1], v[1]), max(a[1], b[1]))
            else:
                continue
            if hi - lo > 8:
                return True
        return False

    def _settle(kind, p, q, mid, others):
        """Slide the middle segment of a Z route off lines already drawn (if that adds no box hits)."""
        pts = _path(kind, p, q, mid)
        if kind not in ("VV", "HH"):
            return pts
        base = mid if mid is not None else ((p[1] + q[1]) / 2 if kind == "VV" else (p[0] + q[0]) / 2)
        lo, hi = (sorted((p[1], q[1])) if kind == "VV" else sorted((p[0], q[0])))
        inside = lo < base < hi

        def hits(ps):
            return sum(_crosses(u, v, b, -8) for u, v in zip(ps, ps[1:]) for b in others)  # keep 8px clear
        h0 = hits(pts)
        for k in range(1, 13):
            if not any(_overlaps(u, v) for u, v in zip(pts, pts[1:])):
                return pts
            for m in (base + 14 * ((k + 1) // 2) * (1 if k % 2 else -1),):
                if inside and not (lo + 8 < m < hi - 8):
                    continue
                cand = _path(kind, p, q, m)
                if hits(cand) <= h0 and not any(_overlaps(u, v) for u, v in zip(cand, cand[1:])):
                    return cand
        return pts

    def _straighten(kind, p, q, sb, tb):
        """V / H routes: put the line inside the shared span (else fall back to a Z route)."""
        if kind == "V":
            lo, hi = max(sb[0], tb[0]) + 4, min(sb[0] + sb[2], tb[0] + tb[2]) - 4
            if lo <= hi:
                xm = min(max(p[0], lo), hi)
                return kind, (xm, p[1]), (xm, q[1])
            return "VV", p, q
        if kind == "H":
            lo, hi = max(sb[1], tb[1]) + 4, min(sb[1] + sb[3], tb[1] + tb[3]) - 4
            if lo <= hi:
                ym = min(max(p[1], lo), hi)
                return kind, (p[0], ym), (q[0], ym)
            return "HH", p, q
        return kind, p, q

    def _leaves(bx, side, nxt):
        x, y, w, h = bx
        return {"top": nxt[1] <= y + 1, "bottom": nxt[1] >= y + h - 1,
                "left": nxt[0] <= x + 1, "right": nxt[0] >= x + w - 1}[side]

    def _cost(pts, a, b, sb, tb, others):
        bad = (not _leaves(sb, a, pts[1])) + (not _leaves(tb, b, pts[-2]))
        bad += sum(_crosses(u, v, sb, 4) or _crosses(u, v, tb, 4) for u, v in zip(pts[1:-1], pts[2:-1]))
        hits = sum(_crosses(u, v, bx) for u, v in zip(pts, pts[1:]) for bx in others)
        over = sum(_overlaps(u, v) for u, v in zip(pts, pts[1:]))
        length = sum(abs(u[0] - v[0]) + abs(u[1] - v[1]) for u, v in zip(pts, pts[1:]))
        return bad, hits, over, length

    TS = (0.5, 0.3, 0.7, 0.15, 0.85, 0.08, 0.92)
    for i, (e, pl) in enumerate(zip(spec["edges"], plans)):
        if pl is None:
            continue
        if pl[0] == "self":
            x, y, w, h = box[e["from"]]
            X = x + w + 30
            pts = [(x + w, y + h * 0.3), (X, y + h * 0.3), (X, y + h * 0.7), (x + w, y + h * 0.7)]
        else:
            sb, tb = box[e["from"]], box[e["to"]]
            others = [bx for bx in solid if bx not in (sb, tb)]
            kind, a, b, mid = pl
            k2, p, q = _straighten(kind, where[(i, "s")], where[(i, "t")], sb, tb)
            pts = _settle(k2, p, q, mid, others)
            bad, hits, _, _ = _cost(pts, a, b, sb, tb, others)
            if bad or hits:
                # the spread ports pushed this line into something: search route shapes x port positions
                best = None
                for c in cand_of.get(i, []):
                    ck, ca, cb, cm = c
                    pref = {"V": 0, "H": 0, "VH": 40, "HV": 40, "VV": 60, "HH": 60}[ck] + (150 if ca == cb else 0)
                    for ts in TS:
                        for tt in TS:
                            k3, p3, q3 = _straighten(ck, _side_point(sb, ca, ts), _side_point(tb, cb, tt), sb, tb)
                            cp = _path(k3, p3, q3, cm)
                            cb_, ch, co, cl = _cost(cp, ca, cb, sb, tb, others)
                            sc = 20000 * cb_ + 8000 * ch + 600 * co + cl + pref + 60 * (abs(ts - 0.5) + abs(tt - 0.5))
                            if best is None or sc < best[0]:
                                best = (sc, k3, p3, q3, cm)
                if best is not None:
                    _, k3, p3, q3, cm = best
                    pts = _settle(k3, p3, q3, cm, others)
        e["points"] = [[round(u), round(v)] for u, v in pts]
        placed.extend((tuple(map(round, u)), tuple(map(round, v))) for u, v in zip(pts, pts[1:]))
