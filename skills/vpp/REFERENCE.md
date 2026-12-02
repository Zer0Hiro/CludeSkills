# vpp internals (read only when changing the scripts or using vpplib directly)

## What converts

| puml | VP result |
|---|---|
| use case: actor, usecase, rectangle (system), package, note, `-->` association, `.>` `<<include>>` / `<<extend>>`, `--|>` generalization | Use Case Diagram with Include / Extend stereotypes, actor generalization and note anchors |
| package diagram: nested packages, `..>` with `<<import>>` / `<<access>>` / any stereotype, notes | Class diagram with packages and stereotyped dependencies |
| class diagram: class / abstract class / interface / enum (with `as` alias, `<<stereotypes>>`, `#colour`), attributes and operations (visibility `- # ~ +`, `{static}`, `{abstract}`, parameters, return types, default values), enum literals, `skinparam class { BackgroundColor<<st>> / BorderColor<<st>> }`, extension, realization, dependency `..>`, association with role + multiplicity on both ends, aggregation `o--`, composition `*--`, navigability `-->`, link labels | Class Diagram with real Attribute / Operation / Parameter / EnumerationLiteral model elements (visibility, static = underlined, abstract = italic), ECB stereotype icons, stereotype colours, association ends, **orthogonal (90 degree) connectors** |
| sequence: participant / actor / boundary / control / entity / database / collections / queue (`as`, stereotypes), `->` `-->` `->>` `<-`, self messages, `[->` found / `->]` lost, `create` / `**`, `activate` / `deactivate` / `destroy`, `++` / `--` shortcuts, `return`, alt / else / opt / loop / par / break / critical / group ... end, `note`, `autonumber` | Interaction (sequence) Diagram: frame, lifelines and actors with robustness icons, nested activations, call / return / create / self messages bound to activations, combined fragments with operands + guards, notes |
| activity (new syntax): `|lanes|`, start/stop/end/kill, `:action;`, if/elseif/else/endif with `(guards)`, repeat / repeat while … is … not …, while/endwhile, fork / fork again / end fork, split, `note left/right` | Activity Diagram with a vertical swimlane (one partition per lane). Decisions, merges, fork/join bars and guards appear as flow names |

Packages (in every diagram type) default to see-through gray (`#C0C0C0`, 50% transparent, so
nesting shows as darker layers) with the name in the tab. A `#colour` on the package in the puml
overrides the fill. The default is `PACKAGE_FILL` / `PACKAGE_TRANSPARENCY` in `spec2vpp.py`.

PlantUML does the layout for use case, package, class and activity diagrams. The scripts run the bundled PlantUML jar with `!pragma layout smetana`,
read positions from its SVG, and rebuild every edge as an orthogonal route between the VP-sized
shapes. So **if the VP layout looks bad, fix the puml layout first** (reorder, add
`-[hidden]->` links, `left to right direction`), then reconvert. Sequence diagrams are laid out by `puml_sequence.py` itself
(lifelines left to right in declaration order, one row per message), which is
deterministic and follows PlantUML's reading order.

Class diagrams: PlantUML's (smetana) positions are scaled up so the VP-sized boxes (which
include every member line) don't overlap, then every line is re-routed orthogonally by
`puml_class.route_orthogonal`. Big diagrams come out busy. Tidy them with `vpp_edit.py`
(below) rather than by hand-editing the spec.

## Environment

- `PLANTUML_JAR`: the path to a plantuml jar. By default it searches the JetBrains plantuml4idea plugin
  folders. `java` must be on PATH.
- `VP_HOME`: the VP install folder (default: newest `C:\Program Files\Visual Paradigm*`). It is
  needed only for rendering.
  Renders from an evaluation licence carry a watermark. That is normal.
- Rendering exports by diagram **name**, so a project with two diagrams of the same name can't render
  either one by name. Rename one of them.

## Using the library directly (edits the specs do not cover)

`vpplib.Project` is the API the converters use. Use it for small edits:

```python
import vpplib
p = vpplib.Project.open("X.vpp")              # or Project.open(src, dst) to write a copy
d = p.diagram_by_name("Use Case Diagram1")
for sh in p.shapes_of(d.id): print(sh.obj.type, sh.id)
p.rename_model(model_id, "New name")
p.delete_diagram(d)                           # drops orphan models too
p.save(); p.close()
```

`vppformat.parse` / `serialize` round-trip VP's definition text byte-for-byte.
`python tests/roundtrip.py X.vpp` checks that for every record in a file. Run it after any
hand-made change.

## Format rules (things that broke and were fixed, keep them true)

- A diagram's `Child` list is a **z-order, front first**, so new shapes are *prepended*. Appending
  them hides containers behind their contents.
- Nested shapes store x/y **relative to the parent shape**. `add_shape` takes absolute coordinates
  and converts them.
- In connector `_points`, the first and middle points are relative to the from-shape's origin and the last is relative to the
  to-shape. The caption x/y is relative to the first point.
- Direction: **Generalization is stored parent->child** (from = general) and **Realization
  interface->implementor**, the reverse of the UML arrow. Spec edges use that order too.
  **Extend is stored base->extension** (spec2vpp flips it). Include and dependency are
  stored as the UML arrow points.
- Enum codes are `65 + index` into VP's constant list: visibility private 66 / protected 67 /
  package 68 / public 71 (an attribute with no value = private); static = scope 65; aggregation
  shared 66 / composite 67 on the *whole's* end; fragment operator 65 + alphabetical index of
  alt, assert, break, consider, critical, ignore, loop, neg, opt, par, seq, strict.
- Class members, parameters, enum literals, activations and message ends are nested records
  inside their owner's definition, not separate MODEL_ELEMENT rows.
- Class fill colour is `_fillColor` (color1). Setting only `background` leaves the box white.
- Sequence: the diagram's `_rootFrame` points at a Frame model that owns the lifelines and
  fragments. Activation shapes have no model row. They point into the lifeline via
  `COMPOSITE_MODEL_ELEMENT_ADDRESS` = `frame:lifeline$activation`. Message points are relative to the
  lifeline shapes. Connectors there must not be border-snapped (`add_connector(snap=False)`).
- Each shape ↔ model pair needs `_masterViewId` + `_modelViews` on the model and
  `metaModelElement` on the shape. `add_shape` does this for you.
- Element templates come from `assets/prototypes.txt`, harvested from real VP-made files by
  `tools/harvest.py`. To support a new element type, draw one in VP and save. Then
  re-run `python tools/harvest.py --blank-from A.vpp A.vpp B.vpp ...` on copies of the files.
  Re-harvest from **all** the sample files at once, or the existing protos are lost.
- VP-made samples can also be produced headlessly with VP's own command-line tools (classes in
  `VP_HOME/lib`: `com.vp.cmd.InstantReverse` for Java to class model, `com.vp.cmd.InstantReverseSD`
  for Java to sequence diagram). That is how the class and sequence prototypes were obtained.
- **Do not use VP's PlantUML import plugin**. Its output is poor, and the user asked not to.

## Limits / not yet done

- Class layout of large diagrams follows PlantUML and comes out wide: the 61-class
  `class_ecb.puml` converts to 17604x4470 with 6 `check` problems. One manual pass with the
  loop below (3 batch files, about 60 moves) brought it to 5347x4216 with 0 problems.
- Class diagrams: notes, packages *around* classes, qualifiers, association classes and
  `together {}` are not converted.
- Sequence: `ref over`, `...` / `|||` spacing, `== dividers ==`, `box` groups and message
  timing are skipped. Return messages are drawn to the caller's lifeline (VP adds no
  automatic return arrows).
- Use-case extension points are drawn from the puml, but they are not stored as VP extension points.
- Package diagrams become a VP *Class Diagram* with packages (there is no PackageDiagram prototype yet).
- Activity `group` / `partition` boxes, `backward:` actions and connectors `(A)` are skipped, with a
  note on stderr.
- Large activity diagrams follow PlantUML's layout faithfully, which can be wide. Tidy them in VP if
  needed.
