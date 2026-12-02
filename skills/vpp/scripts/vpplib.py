"""Read / write Visual Paradigm .vpp projects directly (no VP running).

A .vpp is a SQLite DB. The tables that matter:

  MODEL_ELEMENT    the UML model (actors, use cases, actions, relationships...)
  DIAGRAM          diagrams
  DIAGRAM_ELEMENT  shapes and connectors on a diagram (each points at a model element)
  PROJECT_INFO     ROOT_MODEL_ELEMENTS_DEFINITION / DIAGRAMS_DEFINITION = root indexes
  PROJECT_FILE     caches (rendered shapes, previews) - safe to drop, VP regenerates

Invariants this module maintains (VP refuses / misbehaves otherwise):
  * model element in parent's Child list (or the root list), refs use the full
    address path  <rootId:...:id>
  * model._masterViewId + model._modelViews  <->  shape.metaModelElement
  * shape in diagram.Child (z-order, FRONT first: prepend!); nested shape in parent.ContainedDiagramElements,
    nested shape x/y are RELATIVE to the parent shape
  * relationships live in relationships/<Type> ModelRelationshipContainers;
    endpoints list them in From/ToSimpleRelationships (or From/ToEndRelationships
    for associations, address suffixed with $endId)
  * connector _points: first + middle points relative to the from-shape absolute
    origin, last point relative to the to-shape absolute origin
"""
import os
import random
import shutil
import sqlite3
import time

from vppformat import Attr, Bare, Obj, Ref, attrs_set, parse, serialize, ser_value

HERE = os.path.dirname(os.path.abspath(__file__))
PROTO_FILE = os.path.join(HERE, "..", "assets", "prototypes.txt")
TEMPLATE_FILE = os.path.join(HERE, "..", "assets", "blank.vpp")

ID_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._"

# relationship model types that use fromModel/toModel (+ Simple relationship lists)
SIMPLE_RELS = {"ControlFlow", "ActivityObjectFlow", "Include", "Extend", "Generalization",
               "Dependency", "Usage", "Realization", "Anchor", "Abstraction"}


def now_ms():
    return int(time.time() * 1000)


def _copy(o):
    return parse(serialize(o))


# ---------------------------------------------------------------- prototypes
_PROTOS = None


def prototypes():
    """{(kind, type): Obj}  kind in MODEL / SHAPE / DIAGRAM."""
    global _PROTOS
    if _PROTOS is None:
        _PROTOS = {}
        with open(PROTO_FILE, encoding="utf-8") as f:
            text = f.read()
        for chunk in text.split("\n#### ")[1:]:
            head, body = chunk.split("\n", 1)
            kind, typ = head.split()
            _PROTOS[(kind, typ)] = parse(body.rstrip("\n"))
    return _PROTOS


def proto(kind, typ):
    p = prototypes().get((kind, typ))
    if p is None:
        raise KeyError(f"no prototype for {kind} {typ}; harvest one from a .vpp that has it "
                       f"(scripts/tools/harvest.py)")
    return _copy(p)


# ---------------------------------------------------------------- records
class Rec:
    """One row (model element / diagram / shape) with its parsed definition."""

    def __init__(self, table, row, obj):
        self.table, self.row, self.obj = table, row, obj
        self.dirty = False
        self.new = False

    @property
    def id(self):
        return self.row["ID"]

    @property
    def name(self):
        return self.obj.name

    def touch(self):
        self.dirty = True


class Project:
    def __init__(self, path):
        self.path = path
        self.con = sqlite3.connect(path)
        self.author = "vpp-skill"
        # optional caption placement: rects (x, y, w, h) captions should avoid / captions placed so far
        self.caption_avoid, self.caption_taken = None, None
        self._ids = set()
        self.models, self.diagrams, self.shapes = {}, {}, {}
        self.deleted = {"MODEL_ELEMENT": set(), "DIAGRAM": set(), "DIAGRAM_ELEMENT": set()}
        self._load()

    # ---------------- io
    @classmethod
    def open(cls, src, dst=None):
        """Open src. If dst is given, src is copied to dst first and dst is edited."""
        if dst and os.path.abspath(src) != os.path.abspath(dst):
            shutil.copyfile(src, dst)
            src = dst
        return cls(src)

    @classmethod
    def new(cls, dst, name=None):
        shutil.copyfile(TEMPLATE_FILE, dst)
        p = cls(dst)
        if name:
            p.rename_project(name)
        return p

    def _rows(self, table):
        cur = self.con.execute(f"select * from {table}")
        cols = [d[0] for d in cur.description]
        for r in cur:
            yield dict(zip(cols, r))

    def _load(self):
        for table, store in (("MODEL_ELEMENT", self.models), ("DIAGRAM", self.diagrams),
                             ("DIAGRAM_ELEMENT", self.shapes)):
            for row in self._rows(table):
                store[row["ID"]] = Rec(table, row, parse(row["DEFINITION"]))
                self._ids.add(row["ID"])
        r = self.con.execute("select ID, ROOT_MODEL_ELEMENTS_DEFINITION, DIAGRAMS_DEFINITION from PROJECT_INFO").fetchone()
        self.project_id = r[0]
        self.root_models = parse(r[1])
        self.root_diagrams = parse(r[2])
        # nested object ids (views, ends, ...) must not be reused either
        for store in (self.models, self.diagrams, self.shapes):
            for rec in store.values():
                self._collect_ids(rec.obj)

    def _collect_ids(self, v):
        if isinstance(v, Obj):
            self._ids.add(v.id)
            for x in v.fields.values():
                self._collect_ids(x)
        elif isinstance(v, list):
            for x in v:
                self._collect_ids(x.value if isinstance(x, Attr) else x)

    def save(self):
        c = self.con
        for table, store in (("MODEL_ELEMENT", self.models), ("DIAGRAM", self.diagrams),
                             ("DIAGRAM_ELEMENT", self.shapes)):
            for rid in self.deleted[table]:
                c.execute(f"delete from {table} where ID=?", (rid,))
            for rec in store.values():
                if not (rec.dirty or rec.new):
                    continue
                rec.row["DEFINITION"] = serialize(rec.obj).encode("utf-8")
                if table == "MODEL_ELEMENT":
                    rec.row["NAME"] = rec.obj.name
                    rec.row["LAST_MOD_AT"] = int(time.time())
                elif table == "DIAGRAM":
                    rec.row["NAME"] = rec.obj.name or ""
                cols = list(rec.row)
                if rec.new:
                    c.execute(f"insert into {table} ({','.join(cols)}) values ({','.join('?' * len(cols))})",
                              [rec.row[k] for k in cols])
                else:
                    sets = ",".join(f"{k}=?" for k in cols if k != "ID")
                    c.execute(f"update {table} set {sets} where ID=?", [rec.row[k] for k in cols if k != "ID"] + [rec.id])
                rec.dirty = rec.new = False
        c.execute("update PROJECT_INFO set ROOT_MODEL_ELEMENTS_DEFINITION=?, DIAGRAMS_DEFINITION=?",
                  (serialize(self.root_models), serialize(self.root_diagrams)))
        c.commit()

    def close(self):
        self.con.close()

    def rename_project(self, name):
        (d,) = self.con.execute("select DEFINITION from PROJECT_INFO").fetchone()
        o = parse(d)
        o.name = name
        self.con.execute("update PROJECT_INFO set NAME=?, DEFINITION=?", (name, serialize(o).encode("utf-8")))

    # ---------------- ids & addresses
    def new_id(self):
        while True:
            i = "".join(random.choice(ID_CHARS) for _ in range(16))
            if i not in self._ids:
                self._ids.add(i)
                return i

    def address(self, model_id):
        """Full address path of a model element, e.g. 'rootId:childId'."""
        parts = []
        cur = model_id
        while cur:
            parts.append(cur)
            cur = self.models[cur].row["PARENT_ID"]
        return ":".join(reversed(parts))

    def mref(self, model_id):
        return Ref(self.address(model_id))

    def sref(self, shape_id):
        return Ref(f"{self.shapes[shape_id].row['DIAGRAM_ID']}:{shape_id}")

    # ---------------- queries
    def find_models(self, type=None, name=None):
        return [r for r in self.models.values()
                if (type is None or r.row["MODEL_TYPE"] == type) and (name is None or r.obj.name == name)]

    def diagram_by_name(self, name):
        for r in self.diagrams.values():
            if r.obj.name == name:
                return r
        return None

    def shapes_of(self, diagram_id):
        return [r for r in self.shapes.values() if r.row["DIAGRAM_ID"] == diagram_id]

    # ---------------- model elements
    def _stamp(self, o, created=True):
        t = now_ms()
        if created:
            o["pmAuthor"] = self.author
            o["pmCreateDateTime"] = str(t)
        o["lastModifiedTime"] = Bare(t)
        o["pmLastModified"] = str(t)

    def create_model(self, type, name, parent=None, fields=None, proto_type=None):
        """Create a model element. parent: model id (or None = project root)."""
        mid = self.new_id()
        try:
            o = proto("MODEL", proto_type or type)
        except KeyError:
            o = Obj(mid, name, type, {"_modelEditable": True})
        o.id, o.name, o.type = mid, name, type
        self._stamp(o)
        o["_modelViews"] = None
        for k, v in (fields or {}).items():
            o[k] = v
        t = int(time.time())
        rec = Rec("MODEL_ELEMENT", {
            "ID": mid, "USER_ID": None, "USER_ID_PARENT": None, "MODEL_TYPE": type,
            "PARENT_ID": parent, "NAME": name, "DEFINITION": b"", "MIRROR_SOURCE": None,
            "AUTHOR": self.author, "CREATE_AT": t, "LAST_MOD_AT": t}, o)
        rec.new = True
        self.models[mid] = rec
        if parent:
            p = self.models[parent]
            p.obj.fields.setdefault("Child", [])
            if p.obj["Child"] is None:
                p.obj["Child"] = []
            p.obj["Child"].append(self.mref(mid))
            p.touch()
        else:
            self.root_models["Child"].append(Ref(mid))
        return rec

    def _list_add(self, rec, key, value):
        lst = rec.obj.get(key)
        if not isinstance(lst, list):
            lst = []
            rec.obj[key] = lst
        lst.append(value)
        rec.touch()

    def relationship_container(self, rel_type):
        roots = [r for r in self.find_models("ModelRelationshipContainer", "relationships")
                 if not r.row["PARENT_ID"]]
        root = roots[0] if roots else self.create_model("ModelRelationshipContainer", "relationships",
                                                        proto_type="ModelRelationshipContainer")
        for r in self.models.values():
            if r.row["MODEL_TYPE"] == "ModelRelationshipContainer" and r.row["PARENT_ID"] == root.id \
                    and r.obj.name == rel_type:
                return r
        return self.create_model("ModelRelationshipContainer", rel_type, parent=root.id)

    def stereotype(self, name, base_type):
        for r in self.find_models("Stereotype", name):
            if r.obj.get("baseType") == base_type:
                return r
        rec = self.create_model("Stereotype", name, fields={"baseType": base_type})
        return rec

    def create_relationship(self, type, frm, to, name=None, fields=None):
        """frm/to: model ids. Returns the relationship Rec."""
        cont = self.relationship_container(type)
        rel = self.create_model(type, name, parent=cont.id, fields=fields)
        if type == "Association":
            ends = []
            for key, end_model, direction in (("from", frm, 0), ("to", to, 1)):
                e = proto("MODEL", "AssociationEnd")
                e.id = self.new_id()
                self._stamp(e)
                q = e.get("qualifier")
                if isinstance(q, Obj):
                    q.id = self.new_id()
                    self._stamp(q)
                e["type"] = self.mref(end_model)
                e["EndModelElement"] = self.mref(end_model)
                e["Direction"] = Bare(direction)
                rel.obj[key] = e
                ends.append(e.id)
            self._list_add(self.models[frm], "FromEndRelationships", Ref(self.address(rel.id) + "$" + ends[0]))
            self._list_add(self.models[to], "ToEndRelationships", Ref(self.address(rel.id) + "$" + ends[1]))
        else:
            rel.obj["fromModel"] = self.mref(frm)
            rel.obj["toModel"] = self.mref(to)
            self._list_add(self.models[frm], "FromSimpleRelationships", self.mref(rel.id))
            self._list_add(self.models[to], "ToSimpleRelationships", self.mref(rel.id))
        if type in ("Include", "Extend"):
            st = self.stereotype(type, type)
            rel.obj["stereotypes"] = [Ref(st.id)]
        return rel

    # ---------------- diagrams
    def create_diagram(self, diagram_type, name, proto_type=None):
        did = self.new_id()
        o = proto("DIAGRAM", proto_type or diagram_type)
        o.id, o.name, o.type = did, name, diagram_type
        t = now_ms()
        o["pmAuthor"] = self.author
        o["pmCreateDateTime"] = str(t)
        o["pmLastModified"] = str(t)
        o["lastModified"] = Bare(t)
        o["Child"] = []
        o["diagramPreviewData_id"] = None
        o["diagramPreviewData_name"] = None
        rec = Rec("DIAGRAM", {"ID": did, "DIAGRAM_TYPE": diagram_type, "PARENT_MODEL_ID": None,
                              "NAME": name, "DEFINITION": b""}, o)
        rec.new = True
        self.diagrams[did] = rec
        self.root_diagrams["Child"].append(Ref(did))
        return rec

    def add_shape(self, diagram, model, shape_type, x, y, w, h, parent=None, fields=None,
                  proto_type=None, master=True):
        """Add a shape for model (Rec or None) at ABSOLUTE x,y. parent: shape Rec."""
        sid = self.new_id()
        o = proto("SHAPE", proto_type or shape_type)
        o.id, o.type = sid, shape_type
        o.name = model.obj.name if model is not None else o.name
        if parent is not None:
            px, py = self.abs_pos(parent)
            rx, ry = x - px, y - py
            o["_parent"] = self.sref(parent.id)
        else:
            rx, ry = x, y
        o["x"], o["y"], o["width"], o["height"] = Bare(round(rx)), Bare(round(ry)), Bare(round(w)), Bare(round(h))
        cap = o.get("_captionUIModel")
        if isinstance(cap, list) and shape_type not in ("Actor",):
            attrs_set(cap, "width", Bare(round(w) + 1))
        if model is not None:
            o["metaModelElement"] = self.mref(model.id)
        for k, v in (fields or {}).items():
            o[k] = v
        rec = Rec("DIAGRAM_ELEMENT", {
            "ID": sid, "SHAPE_TYPE": shape_type, "DIAGRAM_ID": diagram.id,
            "MODEL_ELEMENT_ID": model.id if model is not None else None,
            "COMPOSITE_MODEL_ELEMENT_ADDRESS": None, "REF_MODEL_ELEMENT_ADDRESS": None,
            "PARENT_ID": parent.id if parent is not None else None, "DEFINITION": b""}, o)
        rec.new = True
        self.shapes[sid] = rec
        # diagram Child is a z-order list, FRONT first (VP prepends new shapes)
        diagram.obj["Child"].insert(0, Ref(f"{diagram.id}:{sid}"))
        diagram.touch()
        if parent is not None:
            self._list_add(parent, "ContainedDiagramElements", Ref(f"{diagram.id}:{sid}"))
        if model is not None:
            if master or not model.obj.get("_masterViewId"):
                model.obj["_masterViewId"] = sid
            view = Obj(self.new_id(), "View", "ModelView", {"container": Ref(diagram.id), "view": sid})
            self._list_add(model, "_modelViews", view)
        return rec

    def abs_pos(self, shape):
        x = y = 0
        cur = shape
        while cur is not None:
            x += int(cur.obj.get("x", Bare(0)))
            y += int(cur.obj.get("y", Bare(0)))
            pid = cur.row["PARENT_ID"]
            cur = self.shapes.get(pid) if pid else None
        return x, y

    def add_connector(self, diagram, rel, frm, to, points, shape_type=None, fields=None, snap=True):
        """points: ABSOLUTE [(x,y),...] from source boundary to target boundary (>=2)."""
        shape_type = shape_type or rel.row["MODEL_TYPE"]
        sid = self.new_id()
        o = proto("SHAPE", shape_type)
        o.id, o.type, o.name = sid, shape_type, rel.obj.name
        fx, fy = self.abs_pos(frm)
        tx, ty = self.abs_pos(to)
        pts = [(round(px), round(py)) for px, py in points]
        # VP misbehaves (can even hide the target container) when an end point lies
        # outside its shape, so snap both ends onto the shape borders.
        if snap:
            pts[0] = snap_to_border(pts[0], (fx, fy, int(frm.obj["width"]), int(frm.obj["height"])))
            pts[-1] = snap_to_border(pts[-1], (tx, ty, int(to.obj["width"]), int(to.obj["height"])))
        pts = [(int(round(px)), int(round(py))) for px, py in pts]   # VP misreads "78.0"
        rel_pts = [(px - fx, py - fy) for px, py in pts[:-1]] + [(pts[-1][0] - tx, pts[-1][1] - ty)]
        o["_points"] = "".join(f"{a},{b};" for a, b in rel_pts)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        o["x"], o["y"] = Bare(min(xs) - 50 - fx), Bare(min(ys) - 50 - fy)
        o["width"], o["height"] = Bare(max(xs) - min(xs) + 100), Bare(max(ys) - min(ys) + 100)
        o["_fromShape"] = self.sref(frm.id)
        o["_toShape"] = self.sref(to.id)
        o["metaModelElement"] = self.mref(rel.id)
        # Caption (name / stereotype label) offset is relative to the first point.
        # Put it at the middle of the polyline.
        cap = o.get("_captionUIModel")
        if isinstance(cap, list):
            mx, my = polyline_mid(pts)
            cw = int(cap_get(cap, "width", 20))
            ch = int(cap_get(cap, "height", 13))
            label = rel.obj.name or ""
            if label:
                cw = max(cw, 7 * max(len(s) for s in label.split("\n")) + 12)
            attrs_set(cap, "width", Bare(cw))
            if self.caption_avoid is not None and label:
                lx, ly = place_caption(pts, cw, ch, self.caption_avoid, self.caption_taken)
            else:
                lx, ly = mx - cw / 2, my - ch / 2 - 8
            attrs_set(cap, "x", Bare(round(lx - pts[0][0])))
            attrs_set(cap, "y", Bare(round(ly - pts[0][1])))
        for k, v in (fields or {}).items():
            o[k] = v
        rec = Rec("DIAGRAM_ELEMENT", {
            "ID": sid, "SHAPE_TYPE": shape_type, "DIAGRAM_ID": diagram.id, "MODEL_ELEMENT_ID": rel.id,
            "COMPOSITE_MODEL_ELEMENT_ADDRESS": None, "REF_MODEL_ELEMENT_ADDRESS": None,
            "PARENT_ID": None, "DEFINITION": b""}, o)
        rec.new = True
        self.shapes[sid] = rec
        # diagram Child is a z-order list, FRONT first (VP prepends new shapes)
        diagram.obj["Child"].insert(0, Ref(f"{diagram.id}:{sid}"))
        diagram.touch()
        rel.obj["_masterViewId"] = sid
        self._list_add(rel, "_modelViews", Obj(self.new_id(), "View", "ModelView",
                                               {"container": Ref(diagram.id), "view": sid}))
        return rec

    # ---------------- deletion
    def _drop_ref_everywhere(self, dead_ids):
        """Remove list items referencing any id in dead_ids from all live records."""
        dead = set(dead_ids)

        def is_dead(item):
            if isinstance(item, Ref):
                path = item.path.split("$")[0]
                return any(p in dead for p in path.split(":"))
            if isinstance(item, Obj) and item.type == "ModelView":
                v = item.get("view")
                c = item.get("container")
                return v in dead or (isinstance(c, Ref) and c.last in dead)
            if isinstance(item, str):
                return item in dead
            return False

        for store in (self.models, self.diagrams, self.shapes):
            for rec in store.values():
                changed = False
                for k, v in list(rec.obj.fields.items()):
                    if isinstance(v, list):
                        nv = [it for it in v if not is_dead(it)]
                        if len(nv) != len(v):
                            rec.obj[k] = nv if nv or k not in ("_modelViews",) else None
                            changed = True
                    elif k == "_masterViewId" and v in dead:
                        views = rec.obj.get("_modelViews") or []
                        rec.obj[k] = views[0]["view"] if views else None
                        changed = True
                if changed:
                    rec.touch()
        for lst in (self.root_models["Child"], self.root_diagrams["Child"]):
            lst[:] = [r for r in lst if not is_dead(r)]

    def delete_diagram(self, diagram, delete_orphan_models=True):
        """Delete a diagram, its shapes, and model elements that are only shown there."""
        sids = [s.id for s in self.shapes_of(diagram.id)]
        mids = {self.shapes[s].row["MODEL_ELEMENT_ID"] for s in sids} - {None}
        dead_models = set()
        if delete_orphan_models:
            for mid in mids:
                views = self.models[mid].obj.get("_modelViews") or []
                if all(isinstance(v, Obj) and v.get("container") == Ref(diagram.id) for v in views):
                    dead_models.add(mid)
            # children of dead models die too
            changed = True
            while changed:
                changed = False
                for r in self.models.values():
                    if r.row["PARENT_ID"] in dead_models and r.id not in dead_models:
                        dead_models.add(r.id)
                        changed = True
            # relationships touching dead models die too
            for r in self.models.values():
                for k in ("fromModel", "toModel"):
                    v = r.obj.get(k)
                    if isinstance(v, Ref) and v.last in dead_models:
                        dead_models.add(r.id)
                for k in ("from", "to"):
                    v = r.obj.get(k)
                    if isinstance(v, Obj) and isinstance(v.get("EndModelElement"), Ref) \
                            and v["EndModelElement"].last in dead_models:
                        dead_models.add(r.id)
        for s in sids:
            del self.shapes[s]
            self.deleted["DIAGRAM_ELEMENT"].add(s)
        for m in dead_models:
            del self.models[m]
            self.deleted["MODEL_ELEMENT"].add(m)
        del self.diagrams[diagram.id]
        self.deleted["DIAGRAM"].add(diagram.id)
        self._drop_ref_everywhere(set(sids) | dead_models | {diagram.id})
        self.con.execute("delete from PROJECT_FILE where PATH like ? or PATH like ?",
                         (f"vpdiagramshapes/{diagram.id}.vps/%", "diagramPreviewData/%"))
        return len(sids), len(dead_models)

    # ---------------- simple edits
    def rename_model(self, model_id, new_name):
        m = self.models[model_id]
        m.obj.name = new_name
        m.touch()
        for s in self.shapes.values():
            if s.row["MODEL_ELEMENT_ID"] == model_id:
                s.obj.name = new_name
                s.touch()


def describe(v, ind=0):
    return ser_value(v, ind)


def cap_get(cap, key, default):
    for it in cap:
        if isinstance(it, Attr) and it.key == key:
            return it.value
    return default


def snap_to_border(p, box):
    """Nearest point on the border of box (x, y, w, h)."""
    x, y, w, h = box
    px = min(max(p[0], x), x + w)
    py = min(max(p[1], y), y + h)
    inside = x < px < x + w and y < py < y + h
    if inside:  # push to the closest edge
        d = {"l": px - x, "r": x + w - px, "t": py - y, "b": y + h - py}
        side = min(d, key=d.get)
        if side == "l":
            px = x
        elif side == "r":
            px = x + w
        elif side == "t":
            py = y
        else:
            py = y + h
    return round(px), round(py)


def place_caption(pts, cw, ch, avoid=(), taken=None):
    """Top-left (absolute) for a cw x ch caption of polyline pts: the midpoint if that spot is free,
    else the first free spot beside a segment (longest segments first). Appends the rect to taken."""
    def free(r):
        n = 0
        for o in list(avoid) + list(taken or []):
            if r[0] < o[0] + o[2] + 2 and o[0] < r[0] + r[2] + 2 and r[1] < o[1] + o[3] + 2 and o[1] < r[1] + r[3] + 2:
                n += 1
        return n
    mx, my = polyline_mid(pts)
    cands = [(mx - cw / 2, my - ch / 2 - 8)]
    segs = sorted(zip(pts, pts[1:]), key=lambda s: -(abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1])))
    for a, b in segs:
        for f in (0.5, 0.3, 0.7, 0.15, 0.85):
            x, y = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
            if abs(a[1] - b[1]) < 1:      # horizontal: above, below
                cands += [(x - cw / 2, y - ch - 4), (x - cw / 2, y + 4)]
            elif abs(a[0] - b[0]) < 1:    # vertical: right, left
                cands += [(x + 6, y - ch / 2), (x - cw - 6, y - ch / 2)]
    best = min(cands, key=lambda c: (free((c[0], c[1], cw, ch)), cands.index(c)))
    if taken is not None:
        taken.append((best[0], best[1], cw, ch))
    return best


def polyline_mid(pts):
    """Point halfway along a polyline."""
    segs = [(a, b, ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5) for a, b in zip(pts, pts[1:])]
    total = sum(s[2] for s in segs)
    if not total:
        return pts[0]
    half = total / 2
    for a, b, ln in segs:
        if half <= ln and ln:
            t = half / ln
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        half -= ln
    return pts[-1]
