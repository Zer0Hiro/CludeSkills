"""PlantUML -> diagram spec (JSON) with PlantUML's own layout.

Runs PlantUML to SVG, then reads geometry back:
  * use case / class / package diagrams: PlantUML tags entities, clusters and links in
    the SVG (data-qualified-name, data-entity-1/2, data-link-type), so the topology AND
    the coordinates come straight from PlantUML's layout.
  * activity diagrams: see puml_activity.py (structure parsed from the source,
    positions matched against the SVG).

usage: python puml2spec.py diagram.puml [-o spec.json] [--name "Diagram name"]

Spec format (all coordinates absolute, top-left, pixels):
  {"diagram": {"type": "usecase|class|package|activity", "name": str},
   "nodes": [{"id", "kind", "name", "x", "y", "w", "h", "parent"?, "abstract"?, "stereotypes"?,
              "extension_points"?, "attributes"?, "operations"?, "lane"?}],
   "edges": [{"kind", "from", "to", "label"?, "stereotype"?, "points": [[x, y], ...]}],
   "lanes": [...]}   (activity only)
Edge from/to: parent->child for generalization / realization (VP's storage order, the
reverse of the UML arrow); otherwise UML arrow direction: extension->base (extend), base->included (include), client->supplier (dependency).
"""
import argparse
import glob
import html
import json
import math
import os
import re
import subprocess
import sys
import tempfile

NUM = r"-?\d+(?:\.\d+)?"


# ---------------------------------------------------------------- plantuml
def plantuml_jar():
    if os.environ.get("PLANTUML_JAR"):
        return os.environ["PLANTUML_JAR"]
    home = os.path.expanduser("~")
    pats = [os.path.join(home, "AppData", "Roaming", "JetBrains", "*", "plugins", "plantuml4idea", "lib", "plantuml*.jar"),
            os.path.join(home, ".vscode", "extensions", "jebbs.plantuml-*", "plantuml.jar"),
            os.path.join(home, "Library", "Application Support", "JetBrains", "*", "plugins", "plantuml4idea", "lib", "plantuml*.jar"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "plantuml*.jar")]
    found = [p for pat in pats for p in glob.glob(pat) if "plantuml4idea" not in os.path.basename(p)]
    if not found:
        sys.exit("plantuml jar not found; set PLANTUML_JAR")
    return sorted(found)[-1]


def run_plantuml(src_text):
    """Return (svg, line_offset) for the PlantUML source (smetana layout, no Graphviz needed).

    line_offset = lines injected before the user's source (shifts data-source-line)."""
    offset = 0
    if "!pragma layout" not in src_text:
        src_text = re.sub(r"(@startuml[^\n]*\n)", r"\1!pragma layout smetana\n", src_text, count=1)
        offset = 1
    d = tempfile.mkdtemp()
    f = os.path.join(d, "in.puml")
    with open(f, "w", encoding="utf-8") as fh:
        fh.write(src_text)
    r = subprocess.run(["java", "-Djava.awt.headless=true", "-jar", plantuml_jar(), "-tsvg", "-charset", "UTF-8", f],
                       capture_output=True, text=True)
    out = os.path.join(d, "in.svg")
    if not os.path.exists(out):
        sys.exit("plantuml failed:\n" + r.stdout + r.stderr)
    with open(out, encoding="utf-8") as fh:
        svg = fh.read()
    if "Syntax Error" in svg or "syntax error" in (r.stderr or "").lower():
        sys.exit("plantuml reports a syntax error:\n" + r.stderr)
    return svg, offset


# ---------------------------------------------------------------- svg helpers
def path_points(d):
    """All coordinate pairs in an SVG path (good enough for bboxes / endpoints)."""
    toks = re.findall(r"[A-Za-z]|" + NUM, d)
    pts, cmd, nums = [], None, []
    for t in toks:
        if t.isalpha():
            cmd, nums = t, []
            continue
        nums.append(float(t))
        if cmd == "A":
            if len(nums) == 7:
                pts.append((nums[5], nums[6]))
                nums = []
        elif len(nums) == 2:
            pts.append((nums[0], nums[1]))
            nums = []
    return pts


def path_route(d):
    """On-curve points of a path (drops bezier control points): the routed polyline."""
    toks = re.findall(r"[A-Za-z]|" + NUM, d)
    pts, cmd, nums = [], None, []
    for t in toks:
        if t.isalpha():
            cmd, nums = t, []
            continue
        nums.append(float(t))
        need = {"C": 6, "Q": 4, "S": 4, "A": 7}.get(cmd, 2)
        if len(nums) == need:
            pts.append((nums[-2], nums[-1]))
            nums = []
    return simplify(pts)


def simplify(pts, eps=12.0):
    """Ramer-Douglas-Peucker: keep only real bends."""
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    L = math.hypot(x2 - x1, y2 - y1) or 1e-9
    dists = [abs((y2 - y1) * px - (x2 - x1) * py + x2 * y1 - y2 * x1) / L for px, py in pts[1:-1]]
    i = max(range(len(dists)), key=dists.__getitem__)
    if dists[i] > eps:
        return simplify(pts[:i + 2], eps)[:-1] + simplify(pts[i + 1:], eps)
    return [pts[0], pts[-1]]


def bbox_of(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def shape_bbox(body, include_text=False):
    pts = []
    for m in re.finditer(r"<rect ([^>]*)/>", body):
        a = attrs(m.group(1))
        x, y, w, h = (float(a.get(k, 0)) for k in ("x", "y", "width", "height"))
        pts += [(x, y), (x + w, y + h)]
    for m in re.finditer(r"<ellipse ([^>]*)/>", body):
        a = attrs(m.group(1))
        cx, cy, rx, ry = (float(a[k]) for k in ("cx", "cy", "rx", "ry"))
        pts += [(cx - rx, cy - ry), (cx + rx, cy + ry)]
    for m in re.finditer(r"<polygon [^>]*points=\"([^\"]+)\"", body):
        nums = [float(v) for v in m.group(1).split(",")]
        pts += list(zip(nums[0::2], nums[1::2]))
    for m in re.finditer(r"<path [^>]*d=\"([^\"]+)\"", body):
        pts += path_points(m.group(1))
    if include_text:
        for t in texts(body):
            pts += [(t["x"], t["y"] - 12), (t["x"] + t["w"], t["y"] + 3)]
    return bbox_of(pts) if pts else None


def attrs(s):
    return dict(re.findall(r'([\w:-]+)="([^"]*)"', s))


def texts(body):
    out = []
    for m in re.finditer(r"<text ([^>]*)>(.*?)</text>", body, re.S):
        a = attrs(m.group(1))
        out.append({"x": float(a.get("x", 0)), "y": float(a.get("y", 0)),
                    "w": float(a.get("textLength", 0)), "text": html.unescape(m.group(2)),
                    "italic": a.get("font-style") == "italic", "bold": a.get("font-weight") == "700"})
    return out


def groups(svg):
    """Top-level <g class=...> groups as (attrs, body). Handles nested <g>."""
    res = []
    for m in re.finditer(r'<g class="(entity|cluster|link)"([^>]*)>', svg):
        start = m.end()
        depth, i = 1, start
        while depth:
            o = svg.find("<g", i)
            c = svg.find("</g>", i)
            if o != -1 and o < c:
                depth += 1
                i = o + 2
            else:
                depth -= 1
                i = c + 4
        a = attrs(m.group(2))
        a["class"] = m.group(1)
        res.append((a, svg[start:i - 4], (m.start(), i)))
    return res


def outside_groups(svg, spans):
    """SVG text not inside any semantic group (raw-drawn shapes)."""
    parts, last = [], 0
    for s, e in sorted(spans):
        if s >= last:
            parts.append(svg[last:s])
            last = e
    parts.append(svg[last:])
    return "".join(parts)


def contains(outer, inner, slack=2):
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return ox - slack <= ix and oy - slack <= iy and ix + iw <= ox + ow + slack and iy + ih <= oy + oh + slack


def dist_to_box(p, b):
    x, y, w, h = b
    dx = max(x - p[0], 0, p[0] - (x + w))
    dy = max(y - p[1], 0, p[1] - (y + h))
    inside = dx == 0 and dy == 0
    if inside:  # distance to the border
        return min(p[0] - x, x + w - p[0], p[1] - y, y + h - p[1])
    return math.hypot(dx, dy)


# ---------------------------------------------------------------- source helpers
KIND_WORDS = {
    "actor": "actor", "usecase": "usecase", "rectangle": "system", "package": "package",
    "folder": "package", "namespace": "package", "frame": "package", "node": "package",
    "class": "class", "abstract": "class", "interface": "interface", "enum": "enum",
    "note": "note", "component": "class", "entity": "class", "object": "class",
}


def source_kind(lines, ln, offset=0):
    """data-source-line is 0-based in the text PlantUML saw (ours has `offset` extra lines).
    Multi-line notes point at their first content line, so also try the line above."""
    if not ln:
        return None
    i = int(ln) - offset
    for j in (i, i - 1):
        if 0 <= j < len(lines):
            k = _line_kind(lines[j].strip())
            if k:
                return k
    return None


def _line_kind(s):
    if s.startswith("("):
        return "usecase"
    if s.startswith(":"):
        return "actor"
    w = re.match(r"(abstract\s+class|\w+)", s)
    if not w:
        return None
    word = w.group(1).split()[0].lower()
    return KIND_WORDS.get(word)


def diagram_type(svg, kinds):
    t = re.search(r'data-diagram-type="(\w+)"', svg)
    t = t.group(1) if t else ""
    if t == "ACTIVITY":
        return "activity"
    if "usecase" in kinds or "actor" in kinds:
        return "usecase"
    if kinds and all(k in ("package", "note") for k in kinds):
        return "package"
    return "class"


# ---------------------------------------------------------------- graph diagrams
def graph_spec(src, svg, name, offset=0):
    lines = src.splitlines()
    gs = groups(svg)
    nodes, by_ent, link_groups = [], {}, []
    for a, body, span in gs:
        if a["class"] == "link":
            link_groups.append((a, body))
            continue
        kind = source_kind(lines, a.get("data-source-line"), offset)
        qn = a.get("data-qualified-name", a.get("id"))
        ts = texts(body)
        if a["class"] == "cluster":
            kind = kind if kind in ("system", "package") else "package"
            # cluster rect/path only (title text is inside)
            bb = shape_bbox(re.sub(r"<text.*?</text>", "", body, flags=re.S))
            title = [t for t in ts if t["bold"]] or ts[:1]
            label = " ".join(t["text"] for t in title) or qn.split(".")[-1]
            node = {"id": a["id"], "qname": qn, "kind": kind, "name": label}
        else:
            node = entity_node(a, body, kind, ts, qn)
            bb = node.pop("_bbox")
        node["x"], node["y"], node["w"], node["h"] = (round(v) for v in bb)
        if a.get("data-source-line"):
            node["_line"] = int(a["data-source-line"]) - offset
        nodes.append(node)
        by_ent[a["id"]] = node

    # Raw-drawn empty packages (PlantUML emits them without a group)
    raw = outside_groups(svg, [g[2] for g in gs])
    for m in re.finditer(r'<path d="([^"]+)"[^>]*fill="#F1F1F1"/>\s*<line [^>]*/>\s*<text ([^>]*)>(.*?)</text>', raw, re.S):
        bb = bbox_of(path_points(m.group(1)))
        label = html.unescape(m.group(3))
        nodes.append({"id": f"raw{len(nodes)}", "kind": "package", "name": label,
                      "x": round(bb[0]), "y": round(bb[1]), "w": round(bb[2]), "h": round(bb[3]), "_raw": True})

    # Links
    edges, pending, link_meta = [], [], []
    for a, body in link_groups:
        m = re.search(r'<path d="([^"]+)"([^>]*)/>', body)
        if not m:
            continue
        pts = path_route(m.group(1))
        p_id = attrs(m.group(2)).get("id", "")
        dashed = "stroke-dasharray" in m.group(2)
        e1, e2 = a.get("data-entity-1"), a.get("data-entity-2")
        ltype = a.get("data-link-type", "")
        label_ts = texts(body)
        label = " ".join(t["text"] for t in label_ts)
        # path id "A-to-B" (arrow at B) or "A-backto-B" (arrow at A); path runs e1 -> e2
        arrow_at_first = "-backto-" in p_id
        start, end = pts[0], pts[-1]
        edge = {"_e1": e1, "_e2": e2, "_start": start, "_end": end, "_route": pts, "_arrow_first": arrow_at_first,
                "ltype": ltype, "dashed": dashed, "label": label}
        pending.append(edge)
        link_meta.append((a, pts))

    # resolve entity ids that have no group: nearest raw box to the link endpoints
    raw_nodes = [n for n in nodes if n.get("_raw")]
    touches = {}
    for e in pending:
        for key, p in (("_e1", e["_start"]), ("_e2", e["_end"])):
            if e[key] not in by_ent:
                touches.setdefault(e[key], []).append(p)
    for ent, pts in touches.items():
        best = min(raw_nodes, key=lambda n: sum(dist_to_box(p, (n["x"], n["y"], n["w"], n["h"])) for p in pts),
                   default=None)
        if best is not None:
            by_ent[ent] = best
    for n in raw_nodes:
        ent = next((k for k, v in by_ent.items() if v is n), None)
        n["id"] = ent or n["id"]
        n.pop("_raw")

    # parents by containment (smallest container)
    containers = [n for n in nodes if n["kind"] in ("system", "package")]
    for n in nodes:
        box = (n["x"], n["y"], n["w"], n["h"])
        best = None
        for c in containers:
            if c is n:
                continue
            cb = (c["x"], c["y"], c["w"], c["h"])
            if contains(cb, box) and (best is None or c["w"] * c["h"] < best["w"] * best["h"]):
                best = c
        if best is not None:
            n["parent"] = best["id"]

    for e in pending:
        a, b = by_ent.get(e["_e1"]), by_ent.get(e["_e2"])
        if a is None or b is None:
            print(f"warning: link {e['_e1']}->{e['_e2']} references an unknown element, skipped", file=sys.stderr)
            continue
        pts = [[round(x), round(y)] for x, y in e["_route"]]
        kind, frm, to = classify_link(e, a, b)
        if kind is None:
            continue
        if frm is not a:  # reverse geometry too
            pts = pts[::-1]
        edge = {"kind": kind, "from": frm["id"], "to": to["id"], "points": pts}
        lab = re.sub(r"«[^»]*»|<<[^>]*>>", "", e["label"]).strip()
        st = re.findall(r"«([^»]*)»|<<([^>]*)>>", e["label"])
        st = [x or y for x, y in st]
        if lab:
            edge["label"] = lab
        if st and kind not in ("include", "extend"):
            edge["stereotype"] = st[0]
        edges.append(edge)

    # note pointers (PlantUML draws "note .. X" as part of the note outline)
    for n in nodes:
        tip = n.pop("_tip", None)
        if tip is None:
            continue
        cands = [m for m in nodes if m is not n and m["kind"] != "note"]
        tgt = min(cands, key=lambda m: dist_to_box(tip, (m["x"], m["y"], m["w"], m["h"])), default=None)
        if tgt is not None:
            edges.append({"kind": "anchor", "from": n["id"], "to": tgt["id"],
                          "points": [[round(n["x"] + n["w"] / 2), round(n["y"] + n["h"])], list(map(round, tip))]})

    for n in nodes:
        n.pop("qname", None)
    kinds = {n["kind"] for n in nodes}
    spec = {"diagram": {"type": diagram_type(svg, kinds), "name": name}, "nodes": nodes, "edges": edges}
    if spec["diagram"]["type"] == "class":
        import puml_class
        return puml_class.enrich(spec, src, svg, offset, link_meta)
    for n in nodes:
        n.pop("_line", None)
    return spec


def entity_node(a, body, kind, ts, qn):
    node = {"id": a["id"], "qname": qn, "kind": kind or "class"}
    stereo = [t["text"].strip("«»") for t in ts if t["text"].startswith("«")]
    plain = [t for t in ts if not t["text"].startswith("«")]
    if stereo:
        node["stereotypes"] = [s for s in stereo if s != "abstract"]
        if "abstract" in stereo:
            node["abstract"] = True
        if not node["stereotypes"]:
            del node["stereotypes"]
    if any(t["italic"] for t in plain[:1]):
        node["abstract"] = True
    k = node["kind"]
    if k == "actor":
        # figure only (ellipse head + body path); the name sits below it in VP too
        fig = re.sub(r"<text.*?</text>", "", body, flags=re.S)
        node["_bbox"] = shape_bbox(fig)
        node["name"] = " ".join(t["text"] for t in plain)
    elif k == "usecase":
        sep = re.search(r"<line [^>]*y1=\"(" + NUM + r")\"", body)
        sep_y = float(sep.group(1)) if sep else None
        title = [t for t in plain if sep_y is None or t["y"] < sep_y]
        rest = [t["text"] for t in plain if sep_y is not None and t["y"] > sep_y]
        node["name"] = " ".join(t["text"] for t in title)
        if rest and rest[0].lower().startswith("extension point"):
            rest = rest[1:]
        if rest:
            node["extension_points"] = rest
        ell = re.search(r"<ellipse [^>]*/>", body)
        node["_bbox"] = shape_bbox(ell.group(0) if ell else body)
    elif k == "note":
        p = re.search(r'<path d="([^"]+)"', body)
        pts = path_points(p.group(1)) if p else []
        # an "opale" note has a pointer: the vertex farthest outside the main box
        node["name"] = "\n".join(t["text"] for t in plain)
        if pts:
            xs = sorted(p[0] for p in pts)
            ys = sorted(p[1] for p in pts)
            core = (min(p[0] for p in pts), ys[0], 0, 0)
            box_pts = [p for p in pts]
            # text bbox is a reliable core; the tip is the point farthest from it
            tb = shape_bbox("".join(f'<rect x="{t["x"]}" y="{t["y"] - 12}" width="{t["w"]}" height="15"/>' for t in plain)) \
                if plain else bbox_of(pts)
            far = max(pts, key=lambda q: dist_to_box(q, tb) if not contains(tb, (q[0], q[1], 0, 0), 0) else -1)
            if dist_to_box(far, tb) > 40:
                node["_tip"] = far
                box_pts = [q for q in pts if dist_to_box(q, tb) < 30]
            node["_bbox"] = bbox_of(box_pts or pts)
        else:
            node["_bbox"] = shape_bbox(body)
    else:  # class-like: name in the header, then attributes / operations separated by lines
        bb = shape_bbox(re.sub(r"<text.*?</text>", "", body, flags=re.S))
        node["_bbox"] = bb
        seps = sorted(float(m.group(1)) for m in re.finditer(r"<line [^>]*y1=\"(" + NUM + r")\"", body))
        head = [t for t in plain if not seps or t["y"] < seps[0]]
        node["name"] = " ".join(t["text"] for t in head) or qn.split(".")[-1]
        if len(seps) >= 1:
            attrs_ = [t["text"] for t in plain if t["y"] > seps[0] and (len(seps) < 2 or t["y"] < seps[1])]
            ops = [t["text"] for t in plain if len(seps) >= 2 and t["y"] > seps[1]]
            if attrs_:
                node["attributes"] = attrs_
            if ops:
                node["operations"] = ops
    return node


def classify_link(e, a, b):
    """Return (kind, from_node, to_node) in UML arrow direction."""
    lt, lab = e["ltype"], e["label"].lower()
    # arrow at second unless "backto"
    src, dst = (b, a) if e["_arrow_first"] else (a, b)
    if lt == "extension":
        return "generalization", src, dst
    if "include" in lab:
        return "include", src, dst
    if "extend" in lab:
        return "extend", src, dst
    if lt == "dependency" or e["dashed"]:
        if "note" in (a["kind"], b["kind"]):
            n, o = (a, b) if a["kind"] == "note" else (b, a)
            return "anchor", n, o
        return "dependency", src, dst
    if lt in ("association", "") and "note" in (a["kind"], b["kind"]):
        n, o = (a, b) if a["kind"] == "note" else (b, a)
        return "anchor", n, o
    if lt == "realization" or lt == "implementation":
        return "realization", src, dst
    # actor - usecase and class associations: keep actor first
    if b["kind"] == "actor" and a["kind"] != "actor":
        return "association", b, a
    return "association", a, b


# ---------------------------------------------------------------- main
def convert(path, name=None):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    svg, offset = run_plantuml(src)
    if name is None:
        name = os.path.splitext(os.path.basename(path))[0]
    if 'data-diagram-type="SEQUENCE"' in svg:
        import puml_sequence
        return puml_sequence.sequence_spec(src, name)
    if 'data-diagram-type="ACTIVITY"' in svg:
        import puml_activity
        return puml_activity.activity_spec(src, svg, name)
    return graph_spec(src, svg, name, offset)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("puml")
    ap.add_argument("-o", "--out")
    ap.add_argument("--name")
    a = ap.parse_args()
    spec = convert(a.puml, a.name)
    out = a.out or os.path.splitext(a.puml)[0] + ".spec.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=1, ensure_ascii=False)
    if spec["diagram"]["type"] == "sequence":
        print(f"{out}: sequence diagram, {len(spec['participants'])} lifelines, {len(spec['messages'])} messages, "
              f"{len(spec['fragments'])} fragments")
    else:
        print(f"{out}: {spec['diagram']['type']} diagram, {len(spec['nodes'])} nodes, {len(spec['edges'])} edges")
