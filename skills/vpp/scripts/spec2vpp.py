"""Diagram spec (JSON) -> Visual Paradigm diagram inside a .vpp file.

usage:
  python spec2vpp.py spec.json --out NEW.vpp [--project-name NAME]        new project
  python spec2vpp.py spec.json --into EXISTING.vpp [--replace] [--backup]  add to a project
  (--name overrides the diagram name; --replace deletes a same-named diagram first)

Spec: see puml2spec.py. Generalization / realization edges are already in VP order
(from=parent/interface, to=child/implementor); extend is flipped to VP's base->extension here.
"""
import argparse
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vpplib  # noqa: E402
from vppformat import Bare, Obj, Ref, attrs_set  # noqa: E402

DIAGRAM_TYPES = {"usecase": "UseCaseDiagram", "class": "ClassDiagram", "package": "ClassDiagram",
                 "activity": "ActivityDiagram", "sequence": "InteractionDiagram"}
FRAGMENT_OPS = ["alt", "assert", "break", "consider", "critical", "ignore", "loop", "neg", "opt", "par",
                "seq", "strict"]  # VP stores 65 + alphabetical index

NODE_TYPES = {  # spec kind -> (model type, shape type)
    "actor": ("Actor", "Actor"), "usecase": ("UseCase", "UseCase"), "system": ("System", "System"),
    "package": ("Package", "Package"), "class": ("Class", "Class"), "interface": ("Class", "Class"),
    "enum": ("Class", "Class"), "note": ("NOTE", "NOTE"),
    "action": ("ActivityAction", "ActivityAction"), "initial": ("InitialNode", "InitialNode"),
    "final": ("ActivityFinalNode", "ActivityFinalNode"), "decision": ("DecisionNode", "DecisionNode"),
    "merge": ("MergeNode", "MergeNode"), "fork": ("ForkNode", "ForkNode"), "join": ("JoinNode", "JoinNode"),
}

VISIBILITY = {"unspecified": 65, "private": 66, "protected": 67, "package": 68, "public": 71}
AGGREGATION = {"shared": 66, "composite": 67}


def rgb(hexcol):
    import re as _re
    named = {"white": "#FFFFFF", "lightblue": "#ADD8E6", "lightgreen": "#90EE90", "lightyellow": "#FFFFE0",
             "pink": "#FFC0CB", "orange": "#FFA500", "yellow": "#FFFF00", "lightgray": "#D3D3D3",
             "lightgrey": "#D3D3D3", "wheat": "#F5DEB3", "lavender": "#E6E6FA"}
    h = named.get(hexcol.lstrip("#").lower(), hexcol)
    if not _re.fullmatch(r"#[0-9A-Fa-f]{6}", h):
        return None
    return [Bare(str(int(h[i:i + 2], 16))) for i in (1, 3, 5)] + [Bare("255")]


# minimum shape sizes so VP's text fits (VP uses an 11pt font)
# default package look: see-through gray (nesting shows as darker layers), name in the tab
PACKAGE_FILL, PACKAGE_TRANSPARENCY = "#C0C0C0", 50
MIN_SIZE = {"UseCase": (90, 40), "ActivityAction": (90, 36), "Package": (60, 40), "Class": (80, 40)}
FIXED_SIZE = {"InitialNode": (20, 20), "ActivityFinalNode": (22, 22), "DecisionNode": (26, 26),
              "MergeNode": (26, 26), "Actor": (30, 60)}


class Builder:
    def __init__(self, project, spec, name=None):
        self.p = project
        self.spec = spec
        self.name = name or spec["diagram"]["name"]
        self.kind = spec["diagram"]["type"]
        self.models, self.shapes = {}, {}
        self.nodes = {n["id"]: n for n in spec.get("nodes", [])}

    # ------------------------------------------------------------ nodes
    def build(self):
        self.d = self.p.create_diagram(DIAGRAM_TYPES[self.kind], self.name)
        if self.kind == "sequence":
            self.build_sequence()
            return self.d
        if self.kind == "activity":
            self.build_activity_frame()
        for n in self.ordered_nodes():
            self.add_node(n)
        if self.kind == "class":  # keep relationship labels off the class boxes
            self.p.caption_avoid = [(n["x"], n["y"], n["w"], n["h"]) for n in self.spec["nodes"]
                                    if n.get("kind") not in ("package", "system", "note")]
            self.p.caption_taken = []
        for e in self.spec["edges"]:
            self.add_edge(e)
        self.p.caption_avoid = self.p.caption_taken = None
        return self.d

    def ordered_nodes(self):
        """Parents before children."""
        done, out = set(), []

        def visit(n):
            if n["id"] in done:
                return
            par = n.get("parent")
            if par and par in self.nodes:
                visit(self.nodes[par])
            done.add(n["id"])
            out.append(n)
        for n in self.spec["nodes"]:
            visit(n)
        return out

    def add_node(self, n):
        mtype, stype = NODE_TYPES[n["kind"]]
        x, y, w, h = n["x"], n["y"], n["w"], n["h"]
        if stype in FIXED_SIZE:
            fw, fh = FIXED_SIZE[stype]
            x, y, w, h = x + (w - fw) / 2, y + (h - fh) / 2, fw, fh
        mw, mh = MIN_SIZE.get(stype, (0, 0))
        w, h = max(w, mw), max(h, mh)

        parent_node = self.nodes.get(n.get("parent"))
        model_parent = None
        parent_shape = None
        if parent_node is not None:
            parent_shape = self.shapes.get(parent_node["id"])
            if parent_node["kind"] in ("system", "package") and n["kind"] != "note":
                model_parent = self.models[parent_node["id"]].id
        lane_comp = None
        if self.kind == "activity":
            model_parent = self.swimlane_model.id if self.swimlane_model is not None else None
            lane_comp = self.lane_comp.get(n.get("lane"))
            parent_shape = lane_comp

        fields = {}
        if n.get("abstract"):
            fields["abstract"] = True
        name = n.get("name", "")
        if n["kind"] == "note":
            fields["documentation_plain"] = name
            fields["documentation"] = name
            name = ""
        m = self.p.create_model(mtype, name, parent=model_parent, fields=fields)
        for st in n.get("stereotypes", []):
            s = self.p.stereotype(st, mtype)
            self.p._list_add(m, "stereotypes", vpplib.Ref(s.id))
        if n["kind"] in ("class", "interface", "enum"):
            self.add_members(m, n)
        if n["kind"] == "interface":
            s = self.p.stereotype("Interface", "Class")
            self.p._list_add(m, "stereotypes", vpplib.Ref(s.id))
        if n["kind"] == "enum":
            s = self.p.stereotype("enumeration", "Class")
            self.p._list_add(m, "stereotypes", vpplib.Ref(s.id))
        sh = self.p.add_shape(self.d, m, stype, x, y, w, h, parent=parent_shape)
        fill = n.get("color") or (PACKAGE_FILL if stype == "Package" else None)
        if fill and rgb(fill):
            sh.obj["background"] = rgb(fill)
            if isinstance(sh.obj.get("_fillColor"), list):
                attrs_set(sh.obj["_fillColor"], "color1", rgb(fill))
                if stype == "Package" and not n.get("color"):
                    attrs_set(sh.obj["_fillColor"], "transparency", Bare(PACKAGE_TRANSPARENCY))
        if stype == "Package":
            sh.obj["showPackageNameStyle"] = Bare(1)  # name in the tab (0 = body, 2 = follow diagram)
        if n.get("border") and rgb(n["border"]) and isinstance(sh.obj.get("_lineModel"), list):
            attrs_set(sh.obj["_lineModel"], "color", rgb(n["border"]))
        if stype == "System" or stype == "Package":
            # big containers: caption box spans the shape
            cap = sh.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "height", Bare(round(h)))
        if stype == "ActivityAction" or stype == "UseCase":
            cap = sh.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "height", Bare(round(h)))
        if stype == "DecisionNode" and name:
            # question text above-right of the diamond, clear of the incoming line
            cap = sh.obj.get("_captionUIModel")
            if isinstance(cap, list):
                lines = name.split("\n")
                cw = max(30, 7 * max(len(l) for l in lines))
                attrs_set(cap, "width", Bare(cw))
                attrs_set(cap, "height", Bare(15 * len(lines)))
                attrs_set(cap, "x", Bare(round(w / 2 + 6)))
                attrs_set(cap, "y", Bare(-15 * len(lines) - 2))
        if stype == "Actor":
            # name label below the figure, wide enough for the whole name, centred
            cap = sh.obj.get("_captionUIModel")
            if isinstance(cap, list):
                cw = max(40, 7 * len(name))
                attrs_set(cap, "width", Bare(cw))
                attrs_set(cap, "x", Bare(round((w - cw) / 2)))
                attrs_set(cap, "y", Bare(round(h)))
        if lane_comp is not None:
            part = self.lane_part[n.get("lane")]
            self.p._list_add(part, "containedElements", self.p.mref(m.id))
        self.models[n["id"]] = m
        self.shapes[n["id"]] = sh

    def nested(self, typ, name, fields=None):
        """A new record that lives inside another model element (member, literal, end ...)."""
        try:
            o = vpplib.proto("MODEL", typ)
        except KeyError:
            o = Obj(None, name, typ, {"_modelEditable": True})
        o.id, o.name, o.type = self.p.new_id(), name, typ
        self.p._stamp(o)
        o["_modelViews"] = None
        for k, v in (fields or {}).items():
            o[k] = v
        return o

    def member_obj(self, it):
        """Structured member (see puml_class.parse_member) -> VP Attribute / Operation record."""
        f = {}
        vis = VISIBILITY.get(it.get("visibility"))
        if vis is not None:
            f["visibility"] = Bare(vis)
        elif it["kind"] == "attribute":
            f["visibility"] = Bare(65)
        if it.get("static"):
            f["scope"] = Bare(65)
        if it["kind"] == "attribute":
            if it.get("type"):
                f["type_string"] = it["type"]
            if it.get("default"):
                f["initialValue_string"] = it["default"]
            return self.nested("Attribute", it["name"], f)
        if it.get("type"):
            f["returnType_string"] = it["type"]
        if it.get("abstract"):
            f["abstract"] = True
        op = self.nested("Operation", it["name"], f)
        params = [self.nested("Parameter", pa["name"], {"type_string": pa["type"]} if pa.get("type") else {})
                  for pa in it.get("params", [])]
        if params:
            op["Child"] = params
        return op

    def add_members(self, m, n):
        import puml_class
        kids = []
        for items in (n.get("attributes", []), n.get("operations", [])):
            for it in items:
                if isinstance(it, str):  # plain text from the SVG fallback
                    it = puml_class.parse_member(it)
                    if it is None:
                        continue
                kids.append(self.member_obj(it))
        for lit in n.get("literals", []):
            kids.append(self.nested("EnumerationLiteral", lit, {"classifiers": [self.p.mref(m.id)]}))
        if kids:
            m.obj["Child"] = kids

    # ------------------------------------------------------------ edges
    def add_edge(self, e):
        a, b = self.models.get(e["from"]), self.models.get(e["to"])
        sa, sb = self.shapes.get(e["from"]), self.shapes.get(e["to"])
        if a is None or b is None:
            print(f"warning: edge {e} references unknown node, skipped", file=sys.stderr)
            return
        pts = [tuple(p) for p in e["points"]]
        k = e["kind"]
        rtype = {"association": "Association", "include": "Include", "extend": "Extend",
                 "generalization": "Generalization", "dependency": "Dependency", "anchor": "Anchor",
                 "realization": "Realization", "flow": "ControlFlow"}[k]
        if k == "extend":
            # VP stores Extend base->extension (it draws the UML arrow itself);
            a, b, sa, sb, pts = b, a, sb, sa, pts[::-1]
        proto_type = None
        if rtype in ("Dependency", "Realization") and ("MODEL", rtype) not in vpplib.prototypes():
            proto_type = "Include"
        rel = self.p.create_relationship(rtype, a.id, b.id, name=e.get("label"),
                                         fields=None) if proto_type is None else \
            self.create_rel_with_proto(rtype, a, b, e.get("label"), proto_type)
        if rtype == "Association":
            for key in ("from", "to"):
                end, spec_end = rel.obj.get(key), e.get(key + "_end") or {}
                if not isinstance(end, Obj):
                    continue
                end["visibility"] = Bare(65)
                if spec_end.get("role"):
                    end.name = spec_end["role"]
                if spec_end.get("multiplicity"):
                    end["multiplicity"] = spec_end["multiplicity"]
                if spec_end.get("aggregation") in AGGREGATION:
                    end["aggregationKind"] = Bare(AGGREGATION[spec_end["aggregation"]])
                if spec_end.get("navigable") is True:
                    end["navigable"] = Bare(0)
                elif spec_end.get("navigable") is False:
                    end["navigable"] = Bare(2)
        if e.get("stereotype"):
            s = self.p.stereotype(e["stereotype"], rtype)
            self.p._list_add(rel, "stereotypes", vpplib.Ref(s.id))
        shape_proto = rtype if ("SHAPE", rtype) in vpplib.prototypes() else             ("Generalization" if rtype == "Realization" else "Include")
        self.p.add_connector(self.d, rel, sa, sb, pts, shape_type=rtype,
                             fields=None) if shape_proto == rtype else \
            self.add_conn_with_proto(rel, sa, sb, pts, rtype, shape_proto)

    def create_rel_with_proto(self, rtype, a, b, name, proto_type):
        cont = self.p.relationship_container(rtype)
        rel = self.p.create_model(rtype, name, parent=cont.id, proto_type=proto_type)
        rel.obj.pop("stereotypes", None)
        rel.obj["fromModel"] = self.p.mref(a.id)
        rel.obj["toModel"] = self.p.mref(b.id)
        self.p._list_add(a, "FromSimpleRelationships", self.p.mref(rel.id))
        self.p._list_add(b, "ToSimpleRelationships", self.p.mref(rel.id))
        return rel

    def add_conn_with_proto(self, rel, sa, sb, pts, rtype, proto_type):
        orig = vpplib.proto

        def patched(kind, typ):
            return orig(kind, proto_type if (kind == "SHAPE" and typ == rtype) else typ)
        vpplib.proto = patched
        try:
            return self.p.add_connector(self.d, rel, sa, sb, pts, shape_type=rtype)
        finally:
            vpplib.proto = orig

    # ------------------------------------------------------------ sequence diagrams
    def build_sequence(self):
        p, spec, d = self.p, self.spec, self.d
        frame = p.create_model("Frame", self.name)
        d.obj["_rootFrame"] = Ref(frame.id)
        d.obj["showSequenceNumbers"] = bool(spec["diagram"].get("autonumber"))
        parts = {q["id"]: q for q in spec["participants"]}
        life, lshape = {}, {}
        # fragments first: shapes added later are drawn in front
        frag_recs = []
        for f in spec["fragments"]:
            op = f["operator"] if f["operator"] in FRAGMENT_OPS else "opt"
            cf = p.create_model("CombinedFragment", "CombinedFragment", parent=frame.id,
                                fields={"interactionOperator": Bare(65 + FRAGMENT_OPS.index(op))})
            frag_recs.append((f, cf))
            p.add_shape(d, cf, "CombinedFragment", f["x"], f["y"], f["w"], f["h"])
        for q in spec["participants"]:
            actor = q["kind"] == "actor"
            mtype = "InteractionActor" if actor else "InteractionLifeLine"
            m = p.create_model(mtype, q["name"], parent=frame.id, proto_type="InteractionLifeLine")
            sts = list(q.get("stereotypes", []))
            if q["kind"] in ("boundary", "control", "entity", "database", "collections", "queue"):
                sts.insert(0, q["kind"])
            for st in sts:
                p._list_add(m, "stereotypes", Ref(p.stereotype(st, mtype).id))
            h = q["line_end"] - q["y"]
            sh = p.add_shape(d, m, mtype, q["x"], q["y"], q["w"], h, proto_type="InteractionLifeLine",
                             fields={"parentFrame": Ref(frame.id)})
            life[q["id"]], lshape[q["id"]] = m, sh
        # activations (nested model objects inside the lifeline)
        acts, act_addr = {}, {}
        for a in spec["activations"]:
            o = self.nested("Activation", "Activation")
            owner = life[a["participant"]]
            if a.get("parent") and a["parent"] in acts:
                parent = acts[a["parent"]]
                if not isinstance(parent.get("activations"), list):
                    parent["activations"] = []
                parent["activations"].append(o)
                addr = act_addr[a["parent"]] + "$" + o.id
            else:
                p._list_add(owner, "activations", o)
                addr = f"{frame.id}:{owner.id}${o.id}"
            acts[a["id"]], act_addr[a["id"]] = o, addr
            sh = p.add_shape(d, None, "Activation", a["x"], a["y"], a["w"], a["h"],
                             fields={"metaModelElement": Ref(addr)})
            sh.row["COMPOSITE_MODEL_ELEMENT_ADDRESS"] = addr
            o["_masterViewId"] = sh.id
            o["_modelViews"] = [Obj(p.new_id(), "View", "ModelView", {"container": Ref(d.id), "view": sh.id})]
            owner.touch()
        # messages
        cont = p.relationship_container("Message")
        mrec = {}
        for m in spec["messages"]:
            kind = m["kind"]
            fields = {"sequenceNumber": m.get("seq", "")}
            if kind == "create":
                fields["type"] = Bare(2)
            elif kind == "self":
                fields["type"] = Bare(4 if m.get("to_act") else 3)
            if kind == "return":
                fields["actionType"] = Obj(p.new_id(), "Return", "ActionTypeReturn", {"_modelViews": None})
            else:
                fields["actionType"] = self.nested("ActionTypeCall", "Call")
            rel = p.create_model("Message", m.get("label") or "", parent=cont.id, fields=fields)
            for key, pid, direction in (("from", m["from"], 0), ("to", m["to"], 1)):
                end = self.nested("MessageEnd", None, {"Direction": Bare(direction)})
                if pid is not None:
                    end["EndModelElement"] = p.mref(life[pid].id)
                    p._list_add(life[pid], "FromEndRelationships" if key == "from" else "ToEndRelationships",
                                Ref(p.address(rel.id) + "$" + end.id))
                rel.obj[key] = end
            if m.get("from_act") in act_addr:
                rel.obj["fromActivation"] = Ref(act_addr[m["from_act"]])
            if m.get("to_act") in act_addr:
                rel.obj["toActivation"] = Ref(act_addr[m["to_act"]])
            y = m["y"]
            if kind == "found":
                end_sh = p.add_shape(d, None, "LostFoundMessageEnd", 10, y - 10, 15, 20)
                frm_sh, to_sh = end_sh, lshape[m["to"]]
                pts = [(25, y), (m["x2"], y)]
            elif kind == "lost":
                x2 = max(q["x"] + q["w"] for q in spec["participants"]) + 30
                end_sh = p.add_shape(d, None, "LostFoundMessageEnd", x2, y - 10, 15, 20)
                frm_sh, to_sh = lshape[m["from"]], end_sh
                pts = [(m["x1"], y), (x2, y)]
            elif kind == "self":
                frm_sh = to_sh = lshape[m["from"]]
                x1 = m["x1"]
                x2 = m.get("x2") or x1
                pts = [(x1, y), (x1 + 32, y), (x1 + 32, y + 22), (x2, y + 22)]
            elif kind == "create":
                frm_sh, to_sh = lshape[m["from"]], lshape[m["to"]]
                tq = parts[m["to"]]
                left = tq["x"] > m["x1"]
                pts = [(m["x1"], y), (tq["x"] if left else tq["x"] + tq["w"], y)]
            else:
                frm_sh, to_sh = lshape[m["from"]], lshape[m["to"]]
                pts = [(m["x1"], y), (m["x2"], y)]
            p.add_connector(d, rel, frm_sh, to_sh, pts, shape_type="Message", snap=False)
            mrec[m["id"]] = rel
        # fragment models: covered lifelines + operands
        for f, cf in frag_recs:
            cf.obj["coveredLifeLines"] = [p.mref(life[pid].id) for pid in f["covered"] if pid in life]
            for k, o in enumerate(f["operands"]):
                om = p.create_model("InteractionOperand", "Operand" + (str(k + 1) if k else ""), parent=cf.id)
                om.obj["guard"] = self.nested("InteractionConstraint", "InteractionConstraint",
                                              {"constraint": o.get("guard") or ""})
                om.obj["messages"] = [p.mref(mrec[mid].id) for mid in o["messages"] if mid in mrec]
                p.add_shape(d, om, "InteractionOperand", f["x"], o["y"], f["w"], o["h"])
        for n in spec.get("notes", []):
            nm = p.create_model("NOTE", "", fields={"documentation_plain": n["text"], "documentation": n["text"]})
            p.add_shape(d, nm, "NOTE", n["x"], n["y"], n["w"], n["h"])

    # ------------------------------------------------------------ activity swimlanes
    def build_activity_frame(self):
        self.swimlane_model = None
        self.lane_comp, self.lane_part = {}, {}
        lanes = self.spec.get("lanes") or []
        if not lanes:
            return
        p = self.p
        sm = p.create_model("ActivitySwimlane2", "Swimlane")
        x0 = min(l["x"] for l in lanes)
        y0 = min(l["y"] for l in lanes)
        H = max(l["y"] + l["h"] for l in lanes) - y0
        W = max(l["x"] + l["w"] for l in lanes) - x0
        ss = p.add_shape(self.d, sm, "ActivitySwimlane2", x0, y0, W, H)
        hdr_ids, comp_ids = [], []
        for lane in lanes:
            part = p.create_model("ActivityPartition", lane["name"], parent=sm.id)
            p._list_add(sm, "verticalPartitions", p.mref(part.id))
            hdr = p.add_shape(self.d, part, "ActivityPartitionHeader", lane["x"], y0, lane["w"], 30, parent=ss)
            cap = hdr.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "height", Bare(30))
            hdr.obj["horizontal"] = False
            comp = p.add_shape(self.d, None, "ActivitySwimlane2Compartment", lane["x"], y0 + 29, lane["w"], H - 29,
                               parent=ss, fields={"verticalPartitionId": hdr.id})
            cap = comp.obj.get("_captionUIModel")
            if isinstance(cap, list):
                attrs_set(cap, "height", Bare(round(H - 29)))
            hdr_ids.append(hdr.id)
            comp_ids.append(comp.id)
            self.lane_comp[lane["name"]] = comp
            self.lane_part[lane["name"]] = part
        ss.obj["verticalPartitionIds"] = hdr_ids
        ss.obj["compartmentIds"] = comp_ids
        self.swimlane_model = sm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", help="a .spec.json, or a .puml (converted on the fly)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--out", help="create a NEW project file")
    g.add_argument("--into", help="add the diagram to an EXISTING project (edited in place)")
    ap.add_argument("--name", help="diagram name (default: from spec)")
    ap.add_argument("--project-name")
    ap.add_argument("--replace", action="store_true", help="delete a diagram with the same name first")
    ap.add_argument("--backup", action="store_true", help="copy EXISTING.vpp to EXISTING.vpp.bak_skill first")
    a = ap.parse_args()
    if a.spec.lower().endswith((".puml", ".plantuml", ".pu", ".txt")):
        import puml2spec
        spec = puml2spec.convert(a.spec, a.name)
    else:
        with open(a.spec, encoding="utf-8") as f:
            spec = json.load(f)
    name = a.name or spec["diagram"]["name"]
    if a.out:
        p = vpplib.Project.new(a.out, a.project_name or os.path.splitext(os.path.basename(a.out))[0])
    else:
        if os.path.exists(a.into + ".lck"):
            sys.exit(f"{a.into} is open in Visual Paradigm (lock file present); close it first")
        if a.backup:
            shutil.copyfile(a.into, a.into + ".bak_skill")
        p = vpplib.Project.open(a.into)
        old = p.diagram_by_name(name)
        if old is not None:
            if not a.replace:
                sys.exit(f"diagram {name!r} already exists in {a.into}; use --replace or --name")
            ns, nm = p.delete_diagram(old)
            print(f"replaced existing diagram {name!r} ({ns} shapes, {nm} model elements removed)")
    t = time.time()
    d = Builder(p, spec, name).build()
    p.save()
    p.close()
    what = (f"{len(spec['participants'])} lifelines, {len(spec['messages'])} messages"
            if spec["diagram"]["type"] == "sequence" else f"{len(spec['nodes'])} nodes, {len(spec['edges'])} edges")
    print(f"wrote diagram {name!r} ({what}) "
          f"to {a.out or a.into} in {time.time() - t:.1f}s")


if __name__ == "__main__":
    main()
