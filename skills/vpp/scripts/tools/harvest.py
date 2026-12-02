"""Build assets/prototypes.txt and assets/blank.vpp from real VP projects.

usage: python harvest.py --blank-from A.vpp  SAMPLE1.vpp [SAMPLE2.vpp ...]

Only needed when VP is upgraded or a new element type must be supported:
draw one instance of the type in VP, save, and re-run this on that file.
Later samples override earlier ones for the same type.
"""
import argparse
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vppformat import Bare, Obj, parse, serialize  # noqa: E402
import vpplib  # noqa: E402

MODEL_DROP = {"_masterViewId", "_modelViews", "ToSimpleRelationships", "FromSimpleRelationships",
              "FromEndRelationships", "ToEndRelationships", "Child", "containedElements", "stereotypes",
              "useCaseDescriptionDiagramId", "userID", "fromModel", "toModel", "from", "to",
              "extensionPoint", "verticalPartitions", "horizontalPartitions", "documentation",
              "documentation_plain", "classifiers", "pmAuthor", "pmCreateDateTime", "pmLastModified",
              "lastModifiedTime", "type", "EndModelElement", "taggedValues", "references",
              "activations", "coveredLifeLines", "messages", "guard", "toActivation", "fromActivation",
              "actionType", "baseClassifier", "operation", "returnType", "sequenceNumber", "arguments",
              "representativeAttribute", "qualifier", "javaDetail", "codeSyncDetail",
              "aggregationKind", "multiplicity", "type_string", "initialValue_string", "returnType_string",
              "visibility", "constraint", "scope", "navigable", "abstract", "javaFinal", "typeModifier"}
SHAPE_DROP = {"_parent", "metaModelElement", "ContainedDiagramElements", "customizedSortDiagramElementIds",
              "_fromShape", "_toShape", "_points", "compartmentIds", "verticalPartitionIds",
              "verticalPartitionId", "x", "y", "width", "height", "horizontalPartitionIds"}
DIAGRAM_DROP = {"Child", "customizedSortDiagramElementIds", "pmAuthor", "pmCreateDateTime",
                "pmLastModified", "lastModified", "diagramPreviewData_id", "diagramPreviewData_name"}

MODEL_TYPES = {"Actor", "UseCase", "System", "Association", "Include", "Extend", "Generalization",
               "Stereotype", "ModelRelationshipContainer", "ActivityAction", "InitialNode",
               "ActivityFinalNode", "FlowFinalNode", "DecisionNode", "MergeNode", "ForkNode", "JoinNode",
               "ControlFlow", "ActivityObjectFlow", "ActivitySwimlane2", "ActivityPartition", "NOTE",
               "Anchor", "Class", "Package", "Dependency", "Usage", "Realization", "Activity",
               "Frame", "InteractionLifeLine", "InteractionActor", "Message", "CombinedFragment",
               "InteractionOperand"}
SHAPE_TYPES = MODEL_TYPES - {"Stereotype", "ModelRelationshipContainer"} | {
    "ActivityPartitionHeader", "ActivitySwimlane2Compartment", "TextBox", "Activation",
    "LostFoundMessageEnd"} - {"Frame"}
DIAGRAM_TYPES = {"UseCaseDiagram", "ActivityDiagram", "ClassDiagram", "PackageDiagram", "InteractionDiagram"}
# records that only occur nested inside another model element (class members, message parts, ...)
NESTED_TYPES = {"Attribute", "Operation", "Parameter", "EnumerationLiteral", "Activation", "MessageEnd",
                "ActionTypeCall", "ActionTypeReturn", "InteractionConstraint", "Qualifier"}


def nested_objs(v):
    """Yield every Obj nested anywhere inside a value."""
    if isinstance(v, Obj):
        yield v
        for x in v.fields.values():
            yield from nested_objs(x)
    elif isinstance(v, list):
        for x in v:
            yield from nested_objs(getattr(x, "value", x))

# Strip from the template: anything users draw (keeps VP's built-in project infrastructure)
USER_TYPES = MODEL_TYPES - {"Stereotype"} | {"Model", "Attribute", "Operation", "Requirement"}


def good_shape(o):
    """Skip half-dead shapes left over from editing (no width etc)."""
    return all(k in o.fields for k in ("x", "width", "height")) and int(o["width"]) > 0


def harvest(samples):
    protos = {}
    for f in samples:
        c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        for typ, d in c.execute("select MODEL_TYPE, DEFINITION from MODEL_ELEMENT"):
            if typ not in MODEL_TYPES:
                continue
            if ("MODEL", typ) in protos.get(f, {}) and typ != "Class":
                continue
            o = parse(d)
            for sub in list(nested_objs(o))[1:]:
                if sub.type in NESTED_TYPES and ("MODEL", sub.type) not in protos.get(f, {}):
                    e = parse(serialize(sub))
                    for k in list(e.fields):
                        if k in MODEL_DROP:
                            del e.fields[k]
                    protos.setdefault(f, {})[("MODEL", sub.type)] = e
            if ("MODEL", typ) in protos.get(f, {}):
                continue
            if typ == "Association" and isinstance(o.get("from"), Obj):
                e = parse(serialize(o["from"]))
                for k in list(e.fields):
                    if k in MODEL_DROP:
                        del e.fields[k]
                protos.setdefault(f, {})[("MODEL", "AssociationEnd")] = e
            for k in list(o.fields):
                if k in MODEL_DROP or (typ == "Class" and k == "abstract"):
                    del o.fields[k]
            protos.setdefault(f, {})[("MODEL", typ)] = o
        for typ, d in c.execute("select SHAPE_TYPE, DEFINITION from DIAGRAM_ELEMENT"):
            if typ not in SHAPE_TYPES or ("SHAPE", typ) in protos.get(f, {}):
                continue
            o = parse(d)
            if "_points" not in o.fields and not good_shape(o):
                continue
            for k in list(o.fields):
                if k in SHAPE_DROP:
                    del o.fields[k]
            protos.setdefault(f, {})[("SHAPE", typ)] = o
        for typ, d in c.execute("select DIAGRAM_TYPE, DEFINITION from DIAGRAM"):
            if typ not in DIAGRAM_TYPES or ("DIAGRAM", typ) in protos.get(f, {}):
                continue
            o = parse(d)
            for k in list(o.fields):
                if k in DIAGRAM_DROP:
                    del o.fields[k]
            if "hiddenDiagramElementIds" in o.fields:
                o["hiddenDiagramElementIds"] = None
            protos.setdefault(f, {})[("DIAGRAM", typ)] = o
    merged = {}
    for f in samples:
        merged.update(protos.get(f, {}))
    return merged


def write_protos(merged, path):
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        out.write("# Prototype definitions harvested from real Visual Paradigm projects.\n"
                  "# One cleaned record per (kind, type); vpplib deep-copies them.\n")
        for (kind, typ) in sorted(merged):
            o = merged[(kind, typ)]
            o.id = "PROTO"
            out.write(f"\n#### {kind} {typ}\n{serialize(o)}\n")


def make_blank(src, dst):
    shutil.copyfile(src, dst)
    p = vpplib.Project(dst)
    dead = set()
    for r in p.models.values():
        views = r.obj.get("_modelViews")
        if r.row["MODEL_TYPE"] in USER_TYPES or views:
            dead.add(r.id)
        if r.row["MODEL_TYPE"] == "Stereotype" and r.obj.get("baseType") in ("Include", "Extend"):
            dead.add(r.id)
    changed = True
    while changed:
        changed = False
        for r in p.models.values():
            if r.row["PARENT_ID"] in dead and r.id not in dead:
                dead.add(r.id)
                changed = True
    for did in list(p.diagrams):
        p.deleted["DIAGRAM"].add(did)
    for sid in list(p.shapes):
        p.deleted["DIAGRAM_ELEMENT"].add(sid)
    for m in dead:
        p.deleted["MODEL_ELEMENT"].add(m)
    all_dead = dead | set(p.diagrams) | set(p.shapes)
    p.diagrams.clear()
    p.shapes.clear()
    for m in dead:
        del p.models[m]
    p._drop_ref_everywhere(all_dead)
    p.root_diagrams["Child"] = []
    p.con.execute("delete from PROJECT_FILE where PATH like 'vpdiagramshapes/%' or PATH like 'diagramPreviewData/%'")
    p.con.execute("delete from TW_HISTORY")
    p.rename_project("Untitled")
    p.save()
    p.con.execute("vacuum")
    p.close()
    print(f"blank template: removed {len(dead)} model elements -> {dst}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", nargs="+")
    ap.add_argument("--blank-from")
    a = ap.parse_args()
    assets = os.path.join(os.path.dirname(__file__), "..", "..", "assets")
    os.makedirs(assets, exist_ok=True)
    merged = harvest(a.samples)
    write_protos(merged, os.path.join(assets, "prototypes.txt"))
    print(f"{len(merged)} prototypes:", ", ".join(f"{k}:{t}" for k, t in sorted(merged)))
    if a.blank_from:
        make_blank(a.blank_from, os.path.join(assets, "blank.vpp"))
