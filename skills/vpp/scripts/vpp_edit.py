"""Inspect and edit an existing .vpp (Visual Paradigm must have it closed).

usage: python vpp_edit.py FILE.vpp COMMAND [args]   (add --backup to keep FILE.vpp.bak_skill)

read-only
  list                                   diagrams with type and element counts
  show    [-d DIAGRAM]                   shapes (name, type, x, y, w, h) and connectors
  members CLASS                          attributes / operations / literals of a class
  check   [-d DIAGRAM]                   layout problems: overlapping shapes, lines through shapes,
                                         lines on top of each other, label collisions, boxes too small
  render  OUT.png [-d D] [--around NAME ...] [--margin 120] [--box X Y W H] [--scale S]
                                         render with VP and crop to the region around NAMEs (globs ok)
                                         or an explicit diagram-coordinate box; whole diagram otherwise.
                                         Scaled to fit 1800px unless --scale is given

model edits (every diagram showing the element follows)
  rename  NAME NEW [--type T]            rename any element (class, actor, use case, package, ...)
  add-member    CLASS "MEMBER" [...]     PlantUML member syntax: "- id : int", "+ run(n : int) : void",
                                         "{static} + MAX : int = 3", enum literal: "RED"
  remove-member CLASS NAME [...]
  set-stereotype NAME ST [--remove]      add (or remove) a stereotype
  set-abstract  CLASS on|off
  delete  NAME [--type T]                element + its shapes + relationships touching it

layout edits (on one diagram; -d may be omitted when the project has one diagram)
  move    NAME X Y [NAME X Y ...] [-d D] [--relative]
                                         move shapes (children move with them); NAME may be a
                                         glob ("*Controller"); lines re-routed once at the end
  resize  NAME W H [-d D]
  fit     [NAME ...] [-d D]              resize class boxes to their content (all if no names)
  color   NAME [NAME ...] #RRGGBB [-d D] [--border] [--transparency PCT]
                                         fill (or border) colour; --transparency 0-100 for the fill
  package-name tab|body [PACKAGE ...]    show package names in the tab (flap) or the body (all if none)
  reroute [-d D] [NAME ...]              re-draw connectors with 90-degree routes (all, or the
                                         ones touching NAMEs); run after moving things
  label   FROM TO TEXT [-d D]            rename the relationship between FROM and TO
  wrap    [PACKAGE ...] [-d D]           fit packages around their contents (all if none), inner first

batch
  batch   FILE|-                         run many commands (one per line, without the .vpp path,
                                         '#' comments) in one go: one re-route, one save

Names match model element names; globs ("*Screen") and paths through enclosing packages
("server.control/event") work for shapes. Use --type (Class, Actor, UseCase, Package, ...) when ambiguous.
"""
import argparse
import fnmatch
import os
import shlex
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vpplib  # noqa: E402
from vppformat import Bare, Obj, Ref, attrs_set  # noqa: E402

CONTAINERS = ("Package", "System", "ActivitySwimlane2", "ActivitySwimlane2Compartment", "CombinedFragment",
              "InteractionOperand")
SWIMLANE_PARTS = ("ActivitySwimlane2", "ActivitySwimlane2Compartment", "ActivityPartitionHeader")


class Editor:
    def __init__(self, path):
        self.path = path
        self.p = vpplib.Project.open(path)
        self.deferred = None  # {diagram_id: set(names) | None(all)} while running a batch

    def flush(self):
        """End of batch: run the re-routes the batch asked for, once per diagram."""
        pend, self.deferred = self.deferred, None
        for did, names in (pend or {}).items():
            self.reroute(self.p.diagrams[did], sorted(names) if names is not None else None)

    # ---------------------------------------------------------- lookup
    def diagram(self, name):
        ds = list(self.p.diagrams.values())
        if name is None:
            if len(ds) == 1:
                return ds[0]
            sys.exit("several diagrams in this project; pick one with -d: " + ", ".join(d.obj.name for d in ds))
        d = self.p.diagram_by_name(name)
        if d is None:
            sys.exit(f"no diagram named {name!r}")
        return d

    def model(self, name, typ=None):
        ms = [m for m in self.p.models.values() if self.mname(m) == name and (typ is None or m.row["MODEL_TYPE"] == typ)
              and m.row["MODEL_TYPE"] not in ("Stereotype", "ModelRelationshipContainer")]
        if not ms:
            sys.exit(f"no element named {name!r}" + (f" of type {typ}" if typ else ""))
        if len(ms) > 1:
            sys.exit(f"{len(ms)} elements named {name!r} ({', '.join(m.row['MODEL_TYPE'] for m in ms)}); use --type")
        return ms[0]

    def path_of(self, s):
        """Names of the enclosing shapes, outermost first, plus the shape's own name."""
        chain, cur = [], s
        while cur is not None:
            chain.append(self.ename(cur))
            pid = cur.row["PARENT_ID"]
            cur = self.p.shapes.get(pid) if pid else None
        return chain[::-1]

    def find_shapes(self, d, pattern, typ=None):
        """Shapes on d matching NAME, a glob ("*Screen"), or a path through enclosing shapes
        ("server.control/event", "common.entity/*/Task"). Only elements shown on d count
        (VP keeps hidden same-named records, e.g. tags)."""
        parts = pattern.split("/")
        out = []
        for s in self.p.shapes_of(d.id):
            m = self.p.models.get(s.row["MODEL_ELEMENT_ID"])
            if m is None or "_points" in s.obj.fields or (typ and m.row["MODEL_TYPE"] != typ):
                continue
            path = self.path_of(s)
            if len(path) < len(parts):
                continue
            if all(fnmatch.fnmatchcase(n or "", p) for n, p in zip(path[-len(parts):], parts)):
                out.append(s)
        return out

    def shape(self, d, name, typ=None):
        ss = self.find_shapes(d, name, typ)
        if not ss:
            sys.exit(f"{name!r} is not shown on diagram {d.obj.name!r}")
        if len(ss) > 1:
            sys.exit(f"{name!r} is ambiguous on {d.obj.name!r}: "
                     + ", ".join("/".join(self.path_of(s)) for s in ss) + " (use a path, or --type)")
        return ss[0]

    def box(self, s):
        x, y = self.p.abs_pos(s)
        return x, y, int(s.obj.get("width", Bare(0))), int(s.obj.get("height", Bare(0)))

    def builder(self):
        import spec2vpp
        return spec2vpp.Builder(self.p, {"diagram": {"type": "class", "name": ""}, "nodes": [], "edges": []})

    # ---------------------------------------------------------- read-only
    def list(self):
        for d in self.p.diagrams.values():
            ss = self.p.shapes_of(d.id)
            conn = sum(1 for s in ss if "_points" in s.obj.fields)
            print(f"{d.obj.name!r:40} {d.row['DIAGRAM_TYPE']:20} {len(ss) - conn} shapes, {conn} connectors")

    def show(self, dname):
        d = self.diagram(dname)
        names = {s.id: (s.obj.name or s.row["SHAPE_TYPE"]) for s in self.p.shapes_of(d.id)}
        for s in sorted(self.p.shapes_of(d.id), key=lambda s: ("_points" in s.obj.fields, s.row["SHAPE_TYPE"])):
            if "_points" in s.obj.fields:
                f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
                fn = names.get(f.last, "?") if isinstance(f, Ref) else "?"
                tn = names.get(t.last, "?") if isinstance(t, Ref) else "?"
                print(f"  {s.row['SHAPE_TYPE']:22} {fn} -> {tn}" + (f"  [{s.obj.name}]" if s.obj.name else ""))
            else:
                x, y, w, h = self.box(s)
                par = s.row["PARENT_ID"]
                print(f"{s.row['SHAPE_TYPE']:24} {str(s.obj.name)!r:40} x={x} y={y} w={w} h={h}"
                      + (f"  in {names.get(par, par)!r}" if par else ""))

    def members(self, cname):
        m = self.model(cname, "Class")
        for k in m.obj.get("Child") or []:
            if isinstance(k, Obj):
                extra = " : " + (k.get("type_string") or k.get("returnType_string") or "") \
                    if (k.get("type_string") or k.get("returnType_string")) else ""
                print(f"{k.type:20} {k.name}{extra}")

    # ---------------------------------------------------------- model edits
    def rename(self, name, new, typ):
        m = self.model(name, typ)
        self.p.rename_model(m.id, new)
        print(f"renamed {m.row['MODEL_TYPE']} {name!r} -> {new!r}")

    def add_member(self, cname, texts):
        import puml_class
        m = self.model(cname, "Class")
        b = self.builder()
        kids = m.obj.get("Child")
        if not isinstance(kids, list):
            kids = []
        for t in texts:
            it = puml_class.parse_member(t)
            if it is None:
                continue
            if it["kind"] == "attribute" and not it["type"] and it["visibility"] is None and t.strip().isupper():
                kids.append(b.nested("EnumerationLiteral", t.strip(), {"classifiers": [self.p.mref(m.id)]}))
            else:
                kids.append(b.member_obj(it))
            print(f"added {it['kind']} {it['name']!r} to {cname}")
        m.obj["Child"] = kids
        m.touch()
        self._fit_views(m)

    def remove_member(self, cname, names):
        m = self.model(cname, "Class")
        kids = [k for k in (m.obj.get("Child") or []) if not (isinstance(k, Obj) and k.name in names)]
        gone = len(m.obj.get("Child") or []) - len(kids)
        m.obj["Child"] = kids
        m.touch()
        print(f"removed {gone} member(s) from {cname}")
        self._fit_views(m)

    def set_stereotype(self, name, st, remove, typ):
        m = self.model(name, typ)
        s = self.p.stereotype(st, m.row["MODEL_TYPE"])
        cur = [r for r in (m.obj.get("stereotypes") or []) if isinstance(r, Ref)]
        if remove:
            cur = [r for r in cur if r.last != s.id]
        elif all(r.last != s.id for r in cur):
            cur.append(Ref(s.id))
        m.obj["stereotypes"] = cur or None
        m.touch()
        self._fit_views(m)
        print(("removed" if remove else "added") + f" <<{st}>> on {name}")

    def set_abstract(self, cname, on):
        m = self.model(cname, "Class")
        if on:
            m.obj["abstract"] = True
        else:
            m.obj.fields.pop("abstract", None)
        m.touch()
        print(f"{cname}: abstract={'on' if on else 'off'}")

    def delete(self, name, typ):
        m = self.model(name, typ)
        nm, ns = self.delete_models({m.id})
        print(f"deleted {name!r}: {nm} model element(s), {ns} shape(s)")

    def delete_models(self, ids):
        """Delete model elements + their children, relationships touching them, and all their shapes."""
        dead = set(ids)
        changed = True
        while changed:
            changed = False
            for r in self.p.models.values():
                if r.id in dead:
                    continue
                kids_dead = r.row["PARENT_ID"] in dead
                rel_dead = any(isinstance(r.obj.get(k), Ref) and r.obj[k].last in dead for k in ("fromModel", "toModel"))
                end_dead = any(isinstance(r.obj.get(k), Obj) and isinstance(r.obj[k].get("EndModelElement"), Ref)
                               and r.obj[k]["EndModelElement"].last in dead for k in ("from", "to"))
                if kids_dead or rel_dead or end_dead:
                    dead.add(r.id)
                    changed = True
        sids = {s.id for s in self.p.shapes.values() if s.row["MODEL_ELEMENT_ID"] in dead}
        # shapes nested inside dead shapes go too
        changed = True
        while changed:
            changed = False
            for s in self.p.shapes.values():
                if s.id not in sids and s.row["PARENT_ID"] in sids:
                    sids.add(s.id)
                    changed = True
        for s in sids:
            del self.p.shapes[s]
            self.p.deleted["DIAGRAM_ELEMENT"].add(s)
        for mid in dead:
            del self.p.models[mid]
            self.p.deleted["MODEL_ELEMENT"].add(mid)
        self.p._drop_ref_everywhere(dead | sids)
        return len(dead), len(sids)

    # ---------------------------------------------------------- layout edits
    def shapes_matching(self, d, pattern, typ=None):
        """Shapes on d for a name / glob / path (exactly one unless the pattern has a wildcard)."""
        if not any(ch in pattern for ch in "*?["):
            return [self.shape(d, pattern, typ)]
        out = self.find_shapes(d, pattern, typ)
        if not out:
            sys.exit(f"nothing on {d.obj.name!r} matches {pattern!r}")
        return out

    def wrap(self, d, names, pad=30, top=40):
        """Shrink/grow packages (and other containers) to fit their contents, innermost first."""
        if names:
            pk = [s for n in names for s in self.shapes_matching(d, n)]
        else:
            pk = [s for s in self.p.shapes_of(d.id) if s.row["SHAPE_TYPE"] in ("Package", "System")]
        pk.sort(key=lambda s: -len(self.path_of(s)))
        for s in pk:
            kids = [k for k in self.p.shapes_of(d.id) if k.row["PARENT_ID"] == s.id and "_points" not in k.obj.fields]
            if not kids:
                continue
            bx = [self.box(k) for k in kids]
            x0, y0 = min(b[0] for b in bx) - pad, min(b[1] for b in bx) - pad - top
            x1, y1 = max(b[0] + b[2] for b in bx) + pad, max(b[1] + b[3] for b in bx) + pad
            px, py = self.p.abs_pos(self.p.shapes[s.row["PARENT_ID"]]) if s.row["PARENT_ID"] else (0, 0)
            for k, b in zip(kids, bx):
                k.obj["x"], k.obj["y"] = Bare(b[0] - x0), Bare(b[1] - y0)
                k.touch()
            s.obj["x"], s.obj["y"] = Bare(x0 - px), Bare(y0 - py)
            s.obj["width"], s.obj["height"] = Bare(x1 - x0), Bare(y1 - y0)
            cap = s.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "width", Bare(x1 - x0 + 1))
            s.touch()
            print(f"wrapped {'/'.join(self.path_of(s))!r}: x={x0} y={y0} w={x1 - x0} h={y1 - y0}")
        self.reroute(d)

    def move(self, d, triples, relative, typ):
        """triples: [(NAME-or-glob, x, y), ...]; lines are re-routed once at the end."""
        moved = []
        for name, x, y in triples:
            for s in self.shapes_matching(d, name, typ):
                if relative:
                    nx, ny = int(s.obj["x"]) + x, int(s.obj["y"]) + y
                else:
                    px, py = (self.p.abs_pos(self.p.shapes[s.row["PARENT_ID"]]) if s.row["PARENT_ID"] else (0, 0))
                    nx, ny = x - px, y - py
                s.obj["x"], s.obj["y"] = Bare(nx), Bare(ny)
                s.touch()
                nm = self.ename(s)
                moved.append(nm)
                print(f"moved {nm!r} to {self.box(s)[:2]}")
        self.reroute(d, moved)

    def resize(self, d, name, w, h, typ):
        s = self.shape(d, name, typ)
        s.obj["width"], s.obj["height"] = Bare(w), Bare(h)
        cap = s.obj.get("_captionUIModel")
        if isinstance(cap, list) and s.row["SHAPE_TYPE"] not in ("Actor",):
            attrs_set(cap, "width", Bare(w + 1))
        s.touch()
        print(f"resized {name!r} to {w}x{h}")
        self.reroute(d, [name])

    def class_size(self, m):
        import puml_class
        n = {"name": m.obj.name, "kind": "class", "attributes": [], "operations": [], "literals": [],
             "stereotypes": []}
        vis = {66: "private", 67: "protected", 68: "package", 71: "public"}
        for k in m.obj.get("Child") or []:
            if not isinstance(k, Obj):
                continue
            v = vis.get(int(k.get("visibility", Bare(65)))) if k.get("visibility") is not None else None
            if k.type == "Attribute":
                n["attributes"].append({"kind": "attribute", "name": k.name, "type": k.get("type_string") or "",
                                        "visibility": v, "default": k.get("initialValue_string")})
            elif k.type == "Operation":
                ps = [{"name": q.name, "type": q.get("type_string") or ""} for q in (k.get("Child") or [])
                      if isinstance(q, Obj)]
                n["operations"].append({"kind": "operation", "name": k.name, "params": ps,
                                        "type": k.get("returnType_string") or "", "visibility": v})
            elif k.type == "EnumerationLiteral":
                n["literals"].append(k.name)
        for r in m.obj.get("stereotypes") or []:
            st = self.p.models.get(r.last) if isinstance(r, Ref) else None
            if st is not None:
                n["stereotypes"].append(st.obj.name)
        return puml_class.vp_class_size(n)

    def _fit_views(self, m):
        if m.row["MODEL_TYPE"] != "Class":
            return
        w, h = self.class_size(m)
        for s in self.p.shapes.values():
            if s.row["MODEL_ELEMENT_ID"] == m.id:
                ow, oh = int(s.obj["width"]), int(s.obj["height"])
                s.obj["width"], s.obj["height"] = Bare(max(w, ow)), Bare(h)
                cap = s.obj.get("_captionUIModel")
                if isinstance(cap, list):
                    attrs_set(cap, "width", Bare(max(w, ow) + 1))
                s.touch()
                d = self.p.diagrams[s.row["DIAGRAM_ID"]]
                self.reroute(d, [m.obj.name], quiet=True)

    def fit(self, d, names):
        n = 0
        for s in self.p.shapes_of(d.id):
            m = self.p.models.get(s.row["MODEL_ELEMENT_ID"])
            if m is None or m.row["MODEL_TYPE"] != "Class" or (names and m.obj.name not in names):
                continue
            w, h = self.class_size(m)
            s.obj["width"], s.obj["height"] = Bare(w), Bare(h)
            cap = s.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "width", Bare(w + 1))
            s.touch()
            n += 1
        print(f"fitted {n} class box(es)")
        self.reroute(d, names or None)

    def color(self, d, names, col, border, typ, transparency=None):
        """Fill (or border) colour of shapes; names may be globs / paths. transparency: 0-100 %."""
        import spec2vpp
        rgb = spec2vpp.rgb(col)
        if rgb is None:
            sys.exit(f"bad colour {col!r}; use #RRGGBB")
        for name in names:
            for s in self.shapes_matching(d, name, typ):
                if border:
                    if isinstance(s.obj.get("_lineModel"), list):
                        attrs_set(s.obj["_lineModel"], "color", rgb)
                else:
                    s.obj["background"] = rgb
                    if isinstance(s.obj.get("_fillColor"), list):
                        attrs_set(s.obj["_fillColor"], "color1", rgb)
                        if transparency is not None:
                            attrs_set(s.obj["_fillColor"], "transparency", Bare(transparency))
                s.touch()
                print(f"coloured {'/'.join(self.path_of(s))!r} {col}"
                      + (f" ({transparency}% transparent)" if transparency is not None and not border else ""))

    def package_name(self, d, where, names):
        """Package name inside the tab ('tab') or in the body ('body'); all packages if no names."""
        val = {"body": 0, "tab": 1, "diagram": 2}.get(where)
        if val is None:
            sys.exit("package-name: use tab, body or diagram")
        pk = ([s for n in names for s in self.shapes_matching(d, n)] if names else
              [s for s in self.p.shapes_of(d.id) if s.row["SHAPE_TYPE"] == "Package"])
        for s in pk:
            s.obj["showPackageNameStyle"] = Bare(val)
            s.touch()
        print(f"{len(pk)} package(s): name in {where}")

    def label(self, d, a, b, text):
        ma, mb = self.model(a), self.model(b)
        for s in self.p.shapes_of(d.id):
            f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
            if not (isinstance(f, Ref) and isinstance(t, Ref)):
                continue
            ends = {self.p.shapes[f.last].row["MODEL_ELEMENT_ID"], self.p.shapes[t.last].row["MODEL_ELEMENT_ID"]}
            if ends == {ma.id, mb.id} and s.row["MODEL_ELEMENT_ID"]:
                self.p.rename_model(s.row["MODEL_ELEMENT_ID"], text)
                print(f"relationship {a} - {b} is now {text!r}")
                return
        sys.exit(f"no relationship between {a!r} and {b!r} on this diagram")

    def reroute(self, d, names=None, quiet=False):
        """Recompute connector routes (90-degree turns) from the current shape boxes."""
        if self.deferred is not None:  # batch mode: one re-route at the end
            self.deferred.setdefault(d.id, set())
            if names is None:
                self.deferred[d.id] = None
            elif self.deferred[d.id] is not None:
                self.deferred[d.id].update(names)
            return
        if d.row["DIAGRAM_TYPE"] == "ActivityDiagram":
            import vpp_ops
            return vpp_ops.reroute_activity(self, d, quiet)
        import puml_class
        shapes = self.p.shapes_of(d.id)
        boxes = {s.id: s for s in shapes if "_points" not in s.obj.fields}
        nodes = [{"id": sid, "kind": "package" if s.row["SHAPE_TYPE"] in CONTAINERS else "class",
                  **dict(zip(("x", "y", "w", "h"), self.box(s)))} for sid, s in boxes.items()]
        want = None
        if names:
            mids = {m.id for m in self.p.models.values() if self.mname(m) in names}
            want = {sid for sid, s in boxes.items() if s.row["MODEL_ELEMENT_ID"] in mids}
        conns = []
        for s in shapes:
            if "_points" not in s.obj.fields or s.row["SHAPE_TYPE"] in ("Message", "ControlFlow", "ActivityObjectFlow"):
                continue
            f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
            if not (isinstance(f, Ref) and isinstance(t, Ref)) or f.last not in boxes or t.last not in boxes:
                continue
            if want is not None and f.last not in want and t.last not in want:
                continue
            conns.append((s, {"from": f.last, "to": t.last, "points": [], "kind": "x"}))
        spec = {"nodes": nodes, "edges": [e for _, e in conns]}
        puml_class.route_orthogonal(spec)
        avoid = [tuple(n[k] for k in ("x", "y", "w", "h")) for n in nodes if n["kind"] != "package"]
        taken = []
        for s, e in conns:
            self.set_points(s, boxes[e["from"]], boxes[e["to"]], [tuple(p) for p in e["points"]], avoid, taken)
        if not quiet:
            print(f"re-routed {len(conns)} connector(s)")

    def set_points(self, s, frm, to, pts, avoid=None, taken=None):
        fx, fy = self.p.abs_pos(frm)
        tx, ty = self.p.abs_pos(to)
        pts = [(int(round(px)), int(round(py))) for px, py in pts]   # VP misreads "78.0"
        rel = [(px - fx, py - fy) for px, py in pts[:-1]] + [(pts[-1][0] - tx, pts[-1][1] - ty)]
        s.obj["_points"] = "".join(f"{a},{b};" for a, b in rel)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        s.obj["x"], s.obj["y"] = Bare(min(xs) - 50 - fx), Bare(min(ys) - 50 - fy)
        s.obj["width"], s.obj["height"] = Bare(max(xs) - min(xs) + 100), Bare(max(ys) - min(ys) + 100)
        cap = s.obj.get("_captionUIModel")
        if isinstance(cap, list):
            cw = int(vpplib.cap_get(cap, "width", 20))
            ch = int(vpplib.cap_get(cap, "height", 13))
            m = self.p.models.get(s.row["MODEL_ELEMENT_ID"])
            if avoid is not None and m is not None and m.obj.name:
                lx, ly = vpplib.place_caption(pts, cw, ch, avoid, taken)
            else:
                mx, my = vpplib.polyline_mid(pts)
                lx, ly = mx - cw / 2, my - ch / 2 - 8
            attrs_set(cap, "x", Bare(round(lx - pts[0][0])))
            attrs_set(cap, "y", Bare(round(ly - pts[0][1])))
        s.touch()


    # ---------------------------------------------------------- geometry (check / render)
    def ename(self, s):
        m = self.p.models.get(s.row["MODEL_ELEMENT_ID"])
        return (self.mname(m) if m is not None else None) or s.obj.name or s.row["SHAPE_TYPE"]

    @staticmethod
    def mname(m):
        """Model name; a note goes by the first line of its text."""
        if m.obj.name:
            return m.obj.name
        if m.row["MODEL_TYPE"] == "NOTE":
            t = m.obj.get("documentation_plain") or m.obj.get("documentation") or ""
            return (t.splitlines() or [""])[0].strip() or None
        return None

    def geometry(self, d):
        """-> (boxes {sid: (name, type, x, y, w, h, is_container)}, lines [(shape, from, to, abs points)])."""
        boxes, lines = {}, []
        for s in self.p.shapes_of(d.id):
            if "_points" in s.obj.fields:
                continue
            x, y, w, h = self.box(s)
            boxes[s.id] = (self.ename(s), s.row["SHAPE_TYPE"], x, y, w, h, s.row["SHAPE_TYPE"] in CONTAINERS)
        for s in self.p.shapes_of(d.id):
            if "_points" not in s.obj.fields:
                continue
            f, t = s.obj.get("_fromShape"), s.obj.get("_toShape")
            if not (isinstance(f, Ref) and isinstance(t, Ref)) or f.last not in self.p.shapes \
                    or t.last not in self.p.shapes:
                continue
            rel = [tuple(int(float(v)) for v in pt.split(",")) for pt in str(s.obj["_points"]).split(";") if pt]
            if len(rel) < 2:
                continue
            fx, fy = self.p.abs_pos(self.p.shapes[f.last])
            tx, ty = self.p.abs_pos(self.p.shapes[t.last])
            pts = [(a + fx, b + fy) for a, b in rel[:-1]] + [(rel[-1][0] + tx, rel[-1][1] + ty)]
            lines.append((s, f.last, t.last, pts))
        return boxes, lines

    @staticmethod
    def seg_cuts_box(a, b, box, pad=2):
        """Does segment a-b pass through the inside of box (x, y, w, h), shrunk by pad? (Liang-Barsky)"""
        x0, y0, x1, y1 = box[0] + pad, box[1] + pad, box[0] + box[2] - pad, box[1] + box[3] - pad
        if x1 <= x0 or y1 <= y0:
            return False
        dx, dy = b[0] - a[0], b[1] - a[1]
        t0, t1 = 0.0, 1.0
        for p_, q_ in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
            if p_ == 0:
                if q_ < 0:
                    return False
            else:
                r = q_ / p_
                if p_ < 0:
                    t0 = max(t0, r)
                else:
                    t1 = min(t1, r)
                if t0 > t1:
                    return False
        return True

    @staticmethod
    def rects_overlap(a, b, gap=0):
        return a[0] < b[0] + b[2] + gap and b[0] < a[0] + a[2] + gap and \
            a[1] < b[1] + b[3] + gap and b[1] < a[1] + a[3] + gap

    def check(self, d):
        """Report layout problems as text; returns the number found."""
        if d.row["DIAGRAM_TYPE"] == "InteractionDiagram":
            print("check covers structural diagrams (class, package, use case, activity); "
                  "sequence layout is generated row by row")
            return 0
        boxes, lines = self.geometry(d)
        ancestors = {}
        for sid in boxes:
            chain, cur = set(), self.p.shapes[sid].row["PARENT_ID"]
            while cur:
                chain.add(cur)
                cur = self.p.shapes[cur].row["PARENT_ID"] if cur in self.p.shapes else None
            ancestors[sid] = chain
        lname = {s.id: f"{boxes[f][0]} - {boxes[t][0]}" for s, f, t, _ in lines if f in boxes and t in boxes}
        problems = {"overlap": [], "crossing": [], "shared": [], "label": [], "small": []}
        items = list(boxes.items())
        # 1. boxes overlapping (not parent/child); a box sticking out of a container counts too
        for i, (sa, A) in enumerate(items):
            for sb, B in items[i + 1:]:
                if sa in ancestors[sb] or sb in ancestors[sa]:
                    continue
                if A[1] in SWIMLANE_PARTS or B[1] in SWIMLANE_PARTS:  # the lane frame itself, not content
                    continue
                ra, rb = A[2:6], B[2:6]
                if not self.rects_overlap(ra, rb):
                    continue
                if A[6] or B[6]:  # container vs something: only bad when it sticks out of the border
                    c, o = (ra, rb) if A[6] else (rb, ra)
                    inside = c[0] <= o[0] and c[1] <= o[1] and o[0] + o[2] <= c[0] + c[2] and o[1] + o[3] <= c[1] + c[3]
                    if inside:
                        continue
                problems["overlap"].append(f"{A[0]} overlaps {B[0]}")
        # 2. lines passing through boxes other than their own ends (containers ignored)
        for s, f, t, pts in lines:
            ends = {f, t} | ancestors.get(f, set()) | ancestors.get(t, set())
            hit = []
            for sid, B in boxes.items():
                if sid in ends or B[6]:
                    continue
                if any(self.seg_cuts_box(a, b, B[2:6]) for a, b in zip(pts, pts[1:])):
                    hit.append(B[0])
            if hit:
                problems["crossing"].append(f"line {lname.get(s.id, s.id)} crosses {', '.join(hit)}")
        # 3. two lines running on top of each other (collinear and overlapping > 12px)
        segs = []
        for s, f, t, pts in lines:
            for a, b in zip(pts, pts[1:]):
                segs.append((s.id, a, b))
        seen = set()
        for i, (ia, a1, a2) in enumerate(segs):
            for ib, b1, b2 in segs[i + 1:]:
                if ia == ib or (ia, ib) in seen:
                    continue
                ov = 0
                if a1[1] == a2[1] and b1[1] == b2[1] and abs(a1[1] - b1[1]) <= 3:
                    ov = min(max(a1[0], a2[0]), max(b1[0], b2[0])) - max(min(a1[0], a2[0]), min(b1[0], b2[0]))
                elif a1[0] == a2[0] and b1[0] == b2[0] and abs(a1[0] - b1[0]) <= 3:
                    ov = min(max(a1[1], a2[1]), max(b1[1], b2[1])) - max(min(a1[1], a2[1]), min(b1[1], b2[1]))
                if ov > 12:
                    seen.add((ia, ib))
                    problems["shared"].append(f"lines {lname.get(ia, ia)} and {lname.get(ib, ib)} "
                                              f"run on top of each other for {ov}px")
        # 4. connector labels on top of boxes or of other labels
        labels = []
        for s, f, t, pts in lines:
            m = self.p.models.get(s.row["MODEL_ELEMENT_ID"])
            text = m.obj.name if m is not None else None
            cap = s.obj.get("_captionUIModel")
            if not text or not isinstance(cap, list):
                continue
            cx = pts[0][0] + int(vpplib.cap_get(cap, "x", 0))
            cy = pts[0][1] + int(vpplib.cap_get(cap, "y", 0))
            labels.append((text, (cx, cy, int(vpplib.cap_get(cap, "width", 7 * len(text))),
                                  int(vpplib.cap_get(cap, "height", 13)))))
        for text, r in labels:
            hit = [B[0] for B in boxes.values() if not B[6] and self.rects_overlap(r, B[2:6])]
            if hit:
                problems["label"].append(f"label {text!r} sits on {', '.join(hit)}")
        for i, (ta, ra) in enumerate(labels):
            for tb, rb in labels[i + 1:]:
                if self.rects_overlap(ra, rb):
                    problems["label"].append(f"labels {ta!r} and {tb!r} overlap")
        # 5. class boxes smaller than their content (text gets cut)
        for sid, B in boxes.items():
            m = self.p.models.get(self.p.shapes[sid].row["MODEL_ELEMENT_ID"])
            if m is not None and m.row["MODEL_TYPE"] == "Class":
                w, h = self.class_size(m)
                if B[4] < w - 4 or B[5] < h - 4:
                    problems["small"].append(f"{B[0]} is {B[4]}x{B[5]}, content needs {w}x{h} (run fit)")
        titles = {"overlap": "overlapping shapes", "crossing": "lines through shapes",
                  "shared": "lines on top of each other", "label": "label collisions",
                  "small": "boxes too small"}
        total = sum(len(v) for v in problems.values())
        xs = [B[2] for B in boxes.values()] + [B[2] + B[4] for B in boxes.values()]
        ys = [B[3] for B in boxes.values()] + [B[3] + B[5] for B in boxes.values()]
        print(f"{d.obj.name!r}: {len(boxes)} shapes, {len(lines)} lines, "
              f"extent {max(xs) - min(xs)}x{max(ys) - min(ys)}; {total} problem(s)")
        for k, v in problems.items():
            if v:
                print(f"\n{titles[k]} ({len(v)}):")
                for line in v:
                    print("  " + line)
        return total

    def render(self, d, out, around=None, box=None, margin=120, scale=None, max_px=1800):
        """Render d with VP, then crop to a region (around elements / explicit box) and scale."""
        import subprocess
        import tempfile
        import vpp_render
        boxes, lines = self.geometry(d)
        xs = [b[2] for b in boxes.values()] + [p[0] for *_, pts in lines for p in pts]
        ys = [b[3] for b in boxes.values()] + [p[1] for *_, pts in lines for p in pts]
        X = [b[2] + b[4] for b in boxes.values()] + [p[0] for *_, pts in lines for p in pts]
        Y = [b[3] + b[5] for b in boxes.values()] + [p[1] for *_, pts in lines for p in pts]
        ox, oy = min(xs) - 3, min(ys) - 3  # VP exports the drawing's bounding box plus 3px
        tmp = tempfile.mkdtemp(prefix="vpp_render_")
        files, msgs = vpp_render.render(self.path, tmp, [d.obj.name])
        if not files:
            sys.exit("render failed: " + "; ".join(msgs))
        full = files[0]
        java = shutil.which("java") or os.path.join(vpp_render.vp_home(), "jre", "bin", "java")
        crop = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "Crop.java")
        size = subprocess.run([java, crop, full], capture_output=True, text=True).stdout.strip()
        iw, ih = (int(v) for v in size.split("x"))
        if (iw, ih) != (max(X) - min(xs) + 6, max(Y) - min(ys) + 6):
            print(f"note: image {iw}x{ih}, expected {max(X) - min(xs) + 6}x{max(Y) - min(ys) + 6}; "
                  "crop may be off by a few px")
        if around:
            sel = [boxes[sh.id] for pat in around for sh in self.find_shapes(d, pat) if sh.id in boxes]
            if not sel:
                sys.exit(f"nothing named {around} on {d.obj.name!r}")
            x0 = min(b[2] for b in sel) - margin
            y0 = min(b[3] for b in sel) - margin
            x1 = max(b[2] + b[4] for b in sel) + margin
            y1 = max(b[3] + b[5] for b in sel) + margin
        elif box:
            x0, y0, x1, y1 = box[0], box[1], box[0] + box[2], box[1] + box[3]
        else:
            x0, y0, x1, y1 = ox, oy, ox + iw, oy + ih
        px, py = max(0, x0 - ox), max(0, y0 - oy)
        pw, ph = min(iw - px, x1 - x0), min(ih - py, y1 - y0)
        if scale is None:
            scale = min(1.0, max_px / max(pw, ph))
        out = os.path.abspath(out)
        r = subprocess.run([java, crop, full, out, str(px), str(py), str(pw), str(ph), str(scale)],
                           capture_output=True, text=True)
        if r.returncode:
            sys.exit("crop failed: " + r.stderr)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"wrote {out}: diagram region x={px + ox} y={py + oy} w={pw} h={ph} at scale {scale:.2f} "
              f"({r.stdout.strip()} px)")


def make_parser():
    import vpp_ops
    ap = argparse.ArgumentParser(description=__doc__ + vpp_ops.HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("command")
    ap.add_argument("args", nargs="*")
    ap.add_argument("-d", "--diagram")
    ap.add_argument("--type")
    ap.add_argument("--relative", action="store_true")
    ap.add_argument("--border", action="store_true")
    ap.add_argument("--transparency", type=int, metavar="PCT")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--backup", action="store_true")
    ap.add_argument("--around", nargs="+", metavar="NAME")
    ap.add_argument("--box", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    ap.add_argument("--margin", type=int, default=120)
    ap.add_argument("--scale", type=float)
    # vpp_ops commands
    ap.add_argument("--kind")
    ap.add_argument("--label")
    ap.add_argument("--mult", nargs="+")
    ap.add_argument("--role", nargs="+")
    ap.add_argument("--stereotype")
    ap.add_argument("--navigable", choices=("yes", "no"))
    ap.add_argument("--gap", type=float)
    ap.add_argument("--from", dest="from_side")
    ap.add_argument("--to", dest="to_side")
    ap.add_argument("--mid", type=int)
    ap.add_argument("--on", nargs="+")
    ap.add_argument("--at", nargs=2, type=int, metavar=("X", "Y"))
    ap.add_argument("--in", dest="inside")
    ap.add_argument("--member", action="append")
    ap.add_argument("--as", dest="as_name")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-removed", action="store_true")
    ap.add_argument("--return", dest="ret", action="store_true")
    ap.add_argument("--guard")
    return ap


READ_ONLY = ("list", "show", "members", "check", "render")


def run(ed, a):
    """Execute one parsed command against an open Editor."""
    c, x = a.command, a.args

    def need(n):
        if len(x) < n:
            sys.exit(f"{c}: expected {n} argument(s); see --help")
    if c == "list":
        ed.list()
    elif c == "show":
        ed.show(a.diagram)
    elif c == "members":
        need(1)
        ed.members(x[0])
    elif c == "check":
        ed.check(ed.diagram(a.diagram))
    elif c == "render":
        need(1)
        ed.render(ed.diagram(a.diagram), x[0], a.around, a.box, a.margin, a.scale)
    elif c == "rename":
        need(2)
        ed.rename(x[0], x[1], a.type)
    elif c == "add-member":
        need(2)
        ed.add_member(x[0], x[1:])
    elif c == "remove-member":
        need(2)
        ed.remove_member(x[0], set(x[1:]))
    elif c == "set-stereotype":
        need(2)
        ed.set_stereotype(x[0], x[1], a.remove, a.type)
    elif c == "set-abstract":
        need(2)
        ed.set_abstract(x[0], x[1].lower() in ("on", "true", "yes", "1"))
    elif c == "delete":
        need(1)
        ed.delete(x[0], a.type)
    elif c == "move":
        need(3)
        if len(x) % 3:
            sys.exit("move: arguments come in NAME X Y triples")
        ed.move(ed.diagram(a.diagram), [(x[i], int(x[i + 1]), int(x[i + 2])) for i in range(0, len(x), 3)],
                a.relative, a.type)
    elif c == "resize":
        need(3)
        ed.resize(ed.diagram(a.diagram), x[0], int(x[1]), int(x[2]), a.type)
    elif c == "fit":
        ed.fit(ed.diagram(a.diagram), x)
    elif c == "color":
        need(2)
        ed.color(ed.diagram(a.diagram), x[:-1], x[-1], a.border, a.type, a.transparency)
    elif c == "package-name":
        need(1)
        ed.package_name(ed.diagram(a.diagram), x[0], x[1:])
    elif c == "wrap":
        ed.wrap(ed.diagram(a.diagram), x)
    elif c == "reroute":
        ed.reroute(ed.diagram(a.diagram), x or None)
    elif c == "label":
        need(3)
        ed.label(ed.diagram(a.diagram), x[0], x[1], x[2])
    else:
        import vpp_ops
        if c not in vpp_ops.COMMANDS:
            sys.exit(f"unknown command {c!r}; see --help")
        handler, _, n = vpp_ops.COMMANDS[c]
        need(n)
        handler(ed, a)


def run_batch(ed, a, ap):
    """batch FILE|-  : one command per line (same syntax, without the .vpp path); '#' comments.
    All edits are applied in memory, lines are re-routed once at the end, then saved once."""
    src = sys.stdin.read() if not a.args or a.args[0] == "-" else open(a.args[0], encoding="utf-8").read()
    ed.deferred = {}
    n, last = 0, []
    for ln in src.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        tokens = shlex.split(ln, posix=True)
        b = ap.parse_args([a.file] + tokens)
        if b.diagram is None:
            b.diagram = a.diagram
        if b.command in ("batch", "render"):
            sys.exit(f"batch: {b.command!r} can't run inside a batch")
        if b.command in ("route", "label-pos"):   # forced routes/labels: after the final re-route
            last.append((ln, b))
            continue
        print(f"> {ln}")
        run(ed, b)
        n += 1
    ed.flush()
    for ln, b in last:
        print(f"> {ln}")
        run(ed, b)
        n += 1
    print(f"batch: {n} command(s)")


def main():
    ap = make_parser()
    a = ap.parse_args()
    if os.path.exists(a.file + ".lck"):
        sys.exit(f"{a.file} is open in Visual Paradigm (lock file present); close it first")
    import vpp_ops
    if a.command == "undo":
        vpp_ops.undo(a.file)
        return
    if a.command == "history":
        vpp_ops.history(a.file)
        return
    read_only = a.command in READ_ONLY or (a.command in vpp_ops.COMMANDS and vpp_ops.COMMANDS[a.command][1])
    if a.backup and not read_only:
        shutil.copyfile(a.file, a.file + ".bak_skill")
    if not read_only:
        vpp_ops.snapshot(a.file)  # for `undo`
    ed = Editor(a.file)
    if a.command == "batch":
        run_batch(ed, a, ap)
    else:
        run(ed, a)
    if not read_only and not getattr(ed, "dry", False):
        ed.p.save()
    ed.p.close()


if __name__ == "__main__":
    main()
