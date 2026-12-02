"""PlantUML activity diagram (new syntax) -> spec.

Structure (nodes, flows, guards, lanes, notes) is parsed from the source.
Positions are taken from PlantUML's SVG by matching shapes:
  actions / decisions with text  -> by text (ties broken by position)
  merges, forks, joins, start/stop -> nearest unmatched shape of that kind
                                      below the node's predecessor, same lane preferred
Edges are re-routed orthogonally between the final (VP-sized) boxes.

Supported: |lanes|, start, stop, end, kill, detach, :action;, if/elseif/else/endif,
repeat / repeat while / backward, while / endwhile, fork / fork again / end fork|merge,
split / split again / end split, note left|right ... end note, note left|right: text.
Ignored (logged): group / partition boxes, detach markers, connectors (A).
"""
import html
import re
import sys

from puml2spec import NUM, attrs, path_points, bbox_of, texts

DECISION = (30, 30)   # VP diamond size
INITIAL = (20, 20)
FINAL = (22, 22)


def clean(t):
    t = t.replace("\\n", "\n")
    t = re.sub(r"\*\*(.*?)\*\*|//(.*?)//|__(.*?)__", lambda m: next(g for g in m.groups() if g is not None), t)
    t = re.sub(r"<[^>]+>", "", t)  # creole/html tags
    return html.unescape(t).strip()


def key(t):
    return re.sub(r"\s+", " ", t).strip().lower()


# ---------------------------------------------------------------- parse
class Graph:
    def __init__(self):
        self.nodes, self.edges, self.lanes, self.notes = [], [], [], []
        self.lane = None

    def node(self, kind, name="", **kw):
        n = {"id": f"n{len(self.nodes)}", "kind": kind, "name": name, "lane": self.lane, **kw}
        self.nodes.append(n)
        return n

    def connect(self, pend, target):
        for src, label in pend:
            e = {"kind": "flow", "from": src["id"], "to": target["id"]}
            if label:
                e["label"] = label
            self.edges.append(e)


def parse(src):
    g = Graph()
    lines = src.splitlines()
    i = 0
    pend = []            # dangling ends: [(node, guard_label)]
    stack = []           # open blocks
    last = None          # last created node (notes attach to it)
    warned = set()

    def lbl(s):
        s = (s or "").strip()
        return clean(s) if s else None

    def add(kind, name=""):
        nonlocal pend, last
        n = g.node(kind, name)
        g.connect(pend, n)
        n["preds"] = [p[0]["id"] for p in pend]
        pend = [(n, None)]
        last = n
        return n

    while i < len(lines):
        raw = lines[i]
        s = raw.strip()
        i += 1
        if not s or s.startswith("'") or s.startswith("@") or s.startswith("skinparam") \
                or s.startswith("title") or s.startswith("!") or s.startswith("hide") \
                or s.startswith("left to right") or s.startswith("top to bottom"):
            continue
        m = re.match(r"^\|(?:#[^|]*\|)?([^|]+)\|", s)
        if m:
            name = m.group(1).strip()
            if name not in g.lanes:
                g.lanes.append(name)
            g.lane = name
            rest = s[m.end():].strip()
            if not rest:
                continue
            s = rest
        if s == "start":
            add("initial")
            continue
        if s in ("stop", "end"):
            add("final")
            pend = []
            continue
        if s in ("kill", "detach"):
            if s == "kill":
                add("final")
            pend = []
            continue
        if s.startswith(":"):
            text = s[1:]
            while not re.search(r"[;|<>/\]}]\s*$", text) and i < len(lines):
                text += "\n" + lines[i].strip()
                i += 1
            text = re.sub(r"[;|<>/\]}]\s*$", "", text)
            add("action", clean(text))
            continue
        m = re.match(r"^if\s*\((.*)\)\s*then\s*(?:\((.*)\))?\s*$", s)
        if m:
            d = add("decision", clean(m.group(1)))
            stack.append({"t": "if", "d": d, "ends": [], "else": False})
            pend = [(d, lbl(m.group(2)))]
            continue
        m = re.match(r"^(?:elseif|else\s*if)\s*\((.*)\)\s*then\s*(?:\((.*)\))?\s*$", s)
        if m and stack and stack[-1]["t"] == "if":
            b = stack[-1]
            b["ends"] += pend
            d2 = g.node("decision", clean(m.group(1)))
            g.connect([(b["d"], None)], d2)
            d2["preds"] = [b["d"]["id"]]
            b["d"] = d2
            pend = [(d2, lbl(m.group(2)))]
            last = d2
            continue
        m = re.match(r"^else\s*(?:\((.*)\))?\s*$", s)
        if m and stack and stack[-1]["t"] == "if":
            b = stack[-1]
            b["ends"] += pend
            b["else"] = True
            pend = [(b["d"], lbl(m.group(1)))]
            continue
        if re.match(r"^end\s*if$", s) and stack and stack[-1]["t"] == "if":
            b = stack.pop()
            ends = b["ends"] + pend
            if not b["else"]:
                ends.append((b["d"], None))
            pend = merge(g, ends, b["d"])
            last = pend[0][0] if pend else last
            continue
        m = re.match(r"^repeat\s*(?::(.*?)[;]?)?\s*$", s)
        if m and not s.startswith("repeat while") and not s.startswith("repeatwhile"):
            r = add("merge")
            r["loop"] = True
            stack.append({"t": "repeat", "r": r})
            if m.group(1):
                add("action", clean(m.group(1)))
            continue
        m = re.match(r"^repeat\s*while\s*\((.*?)\)\s*(?:is\s*\((.*?)\))?\s*(?:not\s*\((.*?)\))?\s*$", s)
        if m and stack and stack[-1]["t"] == "repeat":
            b = stack.pop()
            d = add("decision", clean(m.group(1)))
            g.edges.append({"kind": "flow", "from": d["id"], "to": b["r"]["id"], "back": True,
                            **({"label": lbl(m.group(2))} if m.group(2) else {})})
            pend = [(d, lbl(m.group(3)))]
            continue
        m = re.match(r"^backward\s*:(.*?);?\s*$", s)
        if m:
            continue  # backward actions are rare; drawn by VP flow back-edge anyway
        m = re.match(r"^while\s*\((.*?)\)\s*(?:is\s*\((.*?)\))?\s*$", s)
        if m:
            d = add("decision", clean(m.group(1)))
            d["loop"] = True
            stack.append({"t": "while", "d": d})
            pend = [(d, lbl(m.group(2)))]
            continue
        m = re.match(r"^end\s*while\s*(?:\((.*?)\))?\s*$", s)
        if m and stack and stack[-1]["t"] == "while":
            b = stack.pop()
            for src, label in pend:
                g.edges.append({"kind": "flow", "from": src["id"], "to": b["d"]["id"], "back": True,
                                **({"label": label} if label else {})})
            pend = [(b["d"], lbl(m.group(1)))]
            continue
        if s in ("fork", "split"):
            f = add("fork")
            stack.append({"t": s, "f": f, "ends": []})
            pend = [(f, None)]
            continue
        if s in ("fork again", "split again") and stack and stack[-1]["t"] in ("fork", "split"):
            b = stack[-1]
            b["ends"] += pend
            pend = [(b["f"], None)]
            continue
        m = re.match(r"^end\s*(fork|merge|split)\s*(?:\{.*\})?$", s)
        if m and stack and stack[-1]["t"] in ("fork", "split"):
            b = stack.pop()
            ends = b["ends"] + pend
            kind = "join" if (m.group(1) == "fork" and b["t"] == "fork") else "merge"
            j = g.node(kind, "")
            g.connect(ends, j)
            j["preds"] = [e[0]["id"] for e in ends]
            j["align"] = b["f"]["id"]
            pend = [(j, None)]
            last = j
            continue
        m = re.match(r"^note\s+(left|right|top|bottom)?\s*(?::\s*(.*))?$", s)
        if m:
            if m.group(2) is not None:
                text = m.group(2)
            else:
                body = []
                while i < len(lines) and not re.match(r"^\s*end\s*note", lines[i]):
                    body.append(lines[i].strip())
                    i += 1
                i += 1
                text = "\n".join(body)
            if last is not None:
                g.notes.append({"text": clean(text), "target": last["id"], "side": m.group(1) or "right"})
            continue
        if re.match(r"^(group|partition|package|rectangle|card)\b", s) or s in ("}", "end group"):
            w = s.split()[0]
            if w not in warned and w != "}":
                print(f"note: '{w}' boxes are not converted (VP has no direct equivalent here)", file=sys.stderr)
                warned.add(w)
            continue
        print(f"warning: unsupported activity line skipped: {s}", file=sys.stderr)
    return g


def merge(g, ends, decision):
    """Close an if: merge all live branch ends (none -> dead end)."""
    if not ends:
        return []
    if len(ends) == 1:
        return ends
    m = g.node("merge", "")
    g.connect(ends, m)
    m["preds"] = [e[0]["id"] for e in ends]
    m["align"] = decision["id"]
    return [(m, None)]


# ---------------------------------------------------------------- svg shapes
def svg_shapes(svg):
    shapes = []
    ts = texts(svg)
    for m in re.finditer(r"<rect ([^>]*)/>", svg):
        a = attrs(m.group(1))
        x, y, w, h = (float(a.get(k, 0)) for k in ("x", "y", "width", "height"))
        if a.get("fill") == "#555":
            shapes.append({"kind": "bar", "box": (x, y, w, h)})
        elif a.get("rx") and a.get("fill", "").upper() != "NONE" and h > 15:
            inside = [t for t in ts if x <= t["x"] <= x + w and y <= t["y"] <= y + h]
            shapes.append({"kind": "action", "box": (x, y, w, h), "text": "\n".join(t["text"] for t in inside)})
    for m in re.finditer(r"<polygon points=\"([^\"]+)\" fill=\"#F1F1F1\"", svg):
        nums = [float(v) for v in m.group(1).split(",")]
        pts = list(zip(nums[0::2], nums[1::2]))
        box = bbox_of(pts)
        x, y, w, h = box
        inside = [t for t in ts if x <= t["x"] <= x + w and y <= t["y"] <= y + h + 2]
        shapes.append({"kind": "diamond", "box": box, "text": "\n".join(t["text"] for t in inside)})
    for m in re.finditer(r"<ellipse ([^>]*)/>", svg):
        a = attrs(m.group(1))
        cx, cy, rx = float(a["cx"]), float(a["cy"]), float(a["rx"])
        if rx == 10 and a.get("fill") not in ("none", None):
            shapes.append({"kind": "initial", "box": (cx - rx, cy - rx, 2 * rx, 2 * rx)})
        elif rx == 11:
            shapes.append({"kind": "final", "box": (cx - rx, cy - rx, 2 * rx, 2 * rx)})
    for m in re.finditer(r"<path d=\"([^\"]+)\"[^>]*fill=\"#FEFFDD\"", svg):
        pts = path_points(m.group(1))
        box = bbox_of(pts)
        if box[2] < 15:  # the folded corner
            continue
        x, y, w, h = box
        inside = [t for t in ts if x <= t["x"] <= x + w and y <= t["y"] <= y + h]
        shapes.append({"kind": "note", "box": box, "text": "\n".join(t["text"] for t in inside)})
    return shapes


def svg_lanes(svg, names):
    xs = sorted({float(a["x1"]) for a in (attrs(m.group(1)) for m in re.finditer(r"<line ([^>]*)/>", svg))
                 if "stroke-width:1.5" in a.get("style", "") and a["x1"] == a["x2"]
                 and float(a["y2"]) - float(a["y1"]) > 100})
    lines = [attrs(m.group(1)) for m in re.finditer(r"<line ([^>]*)/>", svg)]
    ys = [(float(a["y1"]), float(a["y2"])) for a in lines if "stroke-width:1.5" in a.get("style", "") and a["x1"] == a["x2"]]
    if len(xs) < 2 or not names:
        return []
    top = min(y[0] for y in ys)
    bottom = max(y[1] for y in ys)
    lanes = []
    for k, name in enumerate(names[:len(xs) - 1]):
        lanes.append({"name": name, "x": round(xs[k]), "y": round(top), "w": round(xs[k + 1] - xs[k]),
                      "h": round(bottom - top)})
    return lanes


# ---------------------------------------------------------------- match
def activity_spec(src, svg, name):
    g = parse(src)
    shapes = svg_shapes(svg)
    lanes = svg_lanes(svg, g.lanes)
    lane_x = {l["name"]: (l["x"], l["x"] + l["w"]) for l in lanes}
    by_id = {n["id"]: n for n in g.nodes}
    used = set()

    def in_lane(box, lane):
        if lane not in lane_x:
            return True
        cx = box[0] + box[2] / 2
        return lane_x[lane][0] <= cx <= lane_x[lane][1]

    def expected(n):
        preds = [by_id[p] for p in n.get("preds", []) if "box" in by_id[p]]
        if n.get("align") and "box" in by_id[n["align"]]:
            a = by_id[n["align"]]["box"]
            ex = a[0] + a[2] / 2
        elif preds:
            ex = preds[0]["box"][0] + preds[0]["box"][2] / 2
        else:
            ex = None
        ey = max((p["box"][1] + p["box"][3] for p in preds), default=None)
        top = max((p["box"][1] + p["box"][3] / 2 for p in preds), default=None)
        return ex, ey, top

    def cost(n, s):
        ex, ey, mid = expected(n)
        bx, by, bw, bh = s["box"]
        c = 0.0 if in_lane(s["box"], n["lane"]) else 2000.0
        if ey is not None:
            dy = by - ey
            if dy >= -2:
                c += dy
            elif by + bh / 2 >= mid - 2:   # beside the predecessor (e.g. a stop next to a decision)
                c += 40 + abs(dy)
            else:
                c += 5000 + abs(dy)
        else:
            c += by * 0.01
        if ex is not None:
            c += abs(bx + bw / 2 - ex) * 0.5
        return c

    kind_map = {"action": "action", "decision": "diamond", "merge": "diamond", "fork": "bar",
                "join": "bar", "initial": "initial", "final": "final"}
    # pass 1: nodes with text, in creation order; pass 2: textless nodes
    for textful in (True, False):
        for n in g.nodes:
            if "box" in n or bool(n["name"]) != textful:
                continue
            want = kind_map[n["kind"]]
            cands = [s for k, s in enumerate(shapes) if k not in used and s["kind"] == want]
            if textful:
                same = [s for s in cands if key(s.get("text", "")) == key(n["name"])]
                cands = same or [s for s in cands if key(n["name"])[:20] in key(s.get("text", ""))]
            else:
                cands = [s for s in cands if not s.get("text")] or cands
            if not cands:
                continue
            best = min(cands, key=lambda s: cost(n, s))
            used.add(shapes.index(best))
            n["box"] = best["box"]
    # unmatched: place below predecessor
    for n in g.nodes:
        if "box" not in n:
            ex, ey, _ = expected(n)
            print(f"warning: no position found for {n['kind']} {n['name']!r}; placed below its predecessor",
                  file=sys.stderr)
            n["box"] = ((ex or 100) - 50, (ey or 100) + 30, 100, 40)

    # VP-sized boxes, centred on PlantUML's
    for n in g.nodes:
        x, y, w, h = n["box"]
        size = {"decision": DECISION, "merge": DECISION, "initial": INITIAL, "final": FINAL}.get(n["kind"])
        if size:
            x, y, w, h = x + (w - size[0]) / 2, y + (h - size[1]) / 2, size[0], size[1]
        if n["kind"] in ("fork", "join"):
            h = 6
        n["box"] = (x, y, w, h)

    nodes = []
    for n in g.nodes:
        x, y, w, h = n["box"]
        out = {"id": n["id"], "kind": n["kind"], "name": n["name"], "x": round(x), "y": round(y),
               "w": round(w), "h": round(h)}
        if n["lane"] and lanes:
            out["lane"] = n["lane"]
        nodes.append(out)
    boxes = {n["id"]: n["box"] for n in g.nodes}
    kinds = {n["id"]: n["kind"] for n in g.nodes}
    edges = []
    rails = []   # vertical detour runs already used: (x, ylo, yhi)
    for e in g.edges:
        e = dict(e)
        e["points"] = route(boxes[e["from"]], boxes[e["to"]], kinds[e["from"]], kinds[e["to"]], e.pop("back", False))
        others = [b for k, b in boxes.items() if k not in (e["from"], e["to"])]
        if blocked(e["points"], others):
            e["points"] = detour(boxes[e["from"]], boxes[e["to"]], kinds[e["from"]], e["points"], others)
        if len(e["points"]) == 4 and e["points"][1][0] == e["points"][2][0]:
            (x, y1), (_, y2) = e["points"][1], e["points"][2]
            lo, hi = min(y1, y2), max(y1, y2)
            while any(abs(x - rx) < 12 and lo < rhi and hi > rlo for rx, rlo, rhi in rails):
                x += 16
            e["points"][1][0] = e["points"][2][0] = x
            rails.append((x, lo, hi))
        edges.append(e)

    # notes
    note_shapes = [s for s in shapes if s["kind"] == "note"]
    for k, note in enumerate(g.notes):
        cand = [s for s in note_shapes if key(s["text"]) == key(note["text"])] or note_shapes[k:k + 1]
        tgt = boxes[note["target"]]
        if cand:
            x, y, w, h = cand[0]["box"]
            note_shapes.remove(cand[0])
        else:
            x, y, w, h = tgt[0] + tgt[2] + 30, tgt[1], 180, 50
        nid = f"note{k}"
        nodes.append({"id": nid, "kind": "note", "name": note["text"], "x": round(x), "y": round(y),
                      "w": round(w), "h": round(h)})
        ncx = x + w / 2
        tcx = tgt[0] + tgt[2] / 2
        p1 = (x if ncx > tcx else x + w, y + h / 2)
        p2 = (tgt[0] + tgt[2] if ncx > tcx else tgt[0], tgt[1] + tgt[3] / 2)
        edges.append({"kind": "anchor", "from": nid, "to": note["target"],
                      "points": [[round(p1[0]), round(p1[1])], [round(p2[0]), round(p2[1])]]})
    return {"diagram": {"type": "activity", "name": name}, "lanes": lanes, "nodes": nodes, "edges": edges}


def route(s, t, sk, tk, back=False):
    sx, sy, sw, sh = s
    tx, ty, tw, th = t
    scx, scy, tcx, tcy = sx + sw / 2, sy + sh / 2, tx + tw / 2, ty + th / 2
    P = lambda *pts: [[round(a), round(b)] for a, b in pts]  # noqa: E731
    if back or ty + th <= sy:  # loop back up: go round the right side
        X = max(sx + sw, tx + tw) + 30
        return P((sx + sw, scy), (X, scy), (X, tcy), (tx + tw, tcy))
    if abs(scx - tcx) < 4:
        return P((scx, sy + sh), (scx, ty))
    if ty >= sy + sh - 2:
        clamp = lambda v, lo, hi: min(max(v, lo + 6), hi - 6)  # noqa: E731
        my = (sy + sh + ty) / 2
        if sk == "fork":   # leave the bar straight above the target if possible
            x0 = clamp(tcx, sx, sx + sw)
            if tk == "join":
                x1 = clamp(x0, tx, tx + tw)
                return P((x0, sy + sh), (x0, ty)) if x0 == x1 else P((x0, sy + sh), (x0, my), (x1, my), (x1, ty))
            return P((x0, sy + sh), (x0, ty)) if abs(x0 - tcx) < 1 else P((x0, sy + sh), (x0, my), (tcx, my), (tcx, ty))
        if tk == "join":   # enter the bar straight below the source if possible
            x1 = clamp(scx, tx, tx + tw)
            return P((scx, sy + sh), (scx, ty)) if abs(x1 - scx) < 1 else P((scx, sy + sh), (scx, my), (x1, my), (x1, ty))
        if sk in ("decision",):  # leave from the side vertex
            sxp = sx if tcx < scx else sx + sw
            return P((sxp, scy), (tcx, scy), (tcx, ty))
        if tk == "merge" and abs(scx - tcx) > tw / 2:
            txp = tx if scx < tcx else tx + tw
            return P((scx, sy + sh), (scx, tcy), (txp, tcy))
        my = (sy + sh + ty) / 2
        return P((scx, sy + sh), (scx, my), (tcx, my), (tcx, ty))
    # side by side
    if tcx > scx:
        return P((sx + sw, scy), (tx, tcy))
    return P((sx, scy), (tx + tw, tcy))


def seg_hits(a, b, box, pad=2):
    x, y, w, h = box
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    return x0 < x + w - pad and x1 > x + pad and y0 < y + h - pad and y1 > y + pad


def blocked(pts, boxes, path_only=False):
    hits = [b for b in boxes for a, c in zip(pts, pts[1:]) if seg_hits(a, c, b)]
    return hits


def detour(s, t, sk, pts, others):
    """Go round whatever the direct route crosses: out to the right, down/up, back in."""
    sx, sy, sw, sh = s
    tx, ty, tw, th = t
    scy, tcy = sy + sh / 2, ty + th / 2
    ylo, yhi = min(scy, tcy), max(scy, tcy)
    X = max(sx + sw, tx + tw)
    for _ in range(10):  # widen until the vertical run is clear
        col = [b for b in others if b[1] < yhi and b[1] + b[3] > ylo and b[0] < X + 25 and b[0] + b[2] > X - 400]
        nx = max([X] + [b[0] + b[2] for b in col if b[0] + b[2] >= X - 400])
        if nx <= X:
            break
        X = nx
    X += 25
    return [[round(a), round(b)] for a, b in ((sx + sw, scy), (X, scy), (X, tcy), (tx + tw, tcy))]
