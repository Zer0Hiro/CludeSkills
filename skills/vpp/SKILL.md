---
name: vpp
description: Create or update Visual Paradigm (.vpp) diagrams without opening Visual Paradigm — convert a PlantUML (.puml) use case, package, class, sequence or activity (swimlane) diagram into a native, editable VP diagram by writing the .vpp file directly, edit existing .vpp diagrams (rename, add/remove class members, move/resize/recolour shapes, re-route lines), then render to PNG to check. Use when the user wants a puml turned into a VP diagram, a diagram added to / replaced in a .vpp, a change made to a .vpp, or to see what is inside a .vpp.
---

# vpp — PlantUML → Visual Paradigm, headless

Team workflow: **plan → puml → refine → vpp**. This skill does the last step.
A `.vpp` is a SQLite database. The scripts here write VP's own model elements
and shapes into it: real actors, use cases, partitions, and so on, not a pasted image. The
result opens in VP as a normal, fully editable diagram.

All scripts are in `scripts/` (Python 3, stdlib only). Run them from that folder.

## The pipeline

```
python puml2spec.py  path/to/diagram.puml  -o diagram.spec.json        # 1. puml -> layout spec
#    (optional) edit the JSON: rename, nudge x/y/w/h, drop an edge
python spec2vpp.py   diagram.spec.json --out NEW.vpp                   # 2a. new project
python spec2vpp.py   diagram.spec.json --into EXISTING.vpp --replace --backup   # 2b. add/replace in a project
python vpp_render.py EXISTING.vpp out_dir [--diagram "Name"]           # 3. render PNG(s) with VP's engine
```

Then **Read the PNG and look at it** before telling the user it is done.
Check that labels are not clipped, arrows point the right way, nothing hides behind a container,
and lines do not cross boxes.

- `--into` edits the file in place. Always pass `--backup` for files you did not create
  (it writes `X.vpp.bak_skill`). `--replace` deletes the diagram with the same name first,
  including its now-orphaned model elements.
- `--name` overrides the diagram name. By default the name is the puml file name.
- **VP must not have the project open.** spec2vpp refuses to run if a `.lck` file is next to
  the .vpp. Ask the user to close it rather than deleting the lock.
- Put scratch specs and renders in the scratchpad, not the repo.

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

## Editing an existing .vpp: `vpp_edit.py`

Works on any .vpp, made by this skill or drawn in VP. VP must have it closed. Pass
`--backup` for files you didn't create.

```
python vpp_edit.py X.vpp list                                  # diagrams
python vpp_edit.py X.vpp show -d "Class Diagram1"              # shapes with x,y,w,h + connectors
python vpp_edit.py X.vpp members User
python vpp_edit.py X.vpp rename AuditLogEntry AuditRecord
python vpp_edit.py X.vpp add-member User "- email : String" "+ deactivate() : void" "{static} + MAX : int = 5"
python vpp_edit.py X.vpp remove-member User passwordHash
python vpp_edit.py X.vpp set-stereotype UserRole important [--remove]
python vpp_edit.py X.vpp set-abstract Resource on
python vpp_edit.py X.vpp delete ReportType                     # element, its shapes and its relationships
python vpp_edit.py X.vpp move User 0 120 --relative            # also re-routes the lines touching it
python vpp_edit.py X.vpp move User 0 120 Event 300 0 "*Screen" 0 -80 --relative   # several / globs
python vpp_edit.py X.vpp resize User 260 200
python vpp_edit.py X.vpp fit                                   # size class boxes to their content
python vpp_edit.py X.vpp color User "#FFE4B5" [--border]
python vpp_edit.py X.vpp color "*" "#C0C0C0" --type Package --transparency 50   # see-through gray packages
python vpp_edit.py X.vpp package-name tab                       # package names in the tab (flap); "body" to undo
python vpp_edit.py X.vpp reroute [User Event]                  # 90-degree re-route (all, or touching NAMEs)
python vpp_edit.py X.vpp label AuditRecord User "was done by"
python vpp_edit.py X.vpp check                                 # text list of layout problems
python vpp_edit.py X.vpp render out.png --around User Event    # VP render cropped to that region
python vpp_edit.py X.vpp render out.png --box 9000 1500 1600 900   # explicit region (diagram coords)
python vpp_edit.py X.vpp batch moves.txt                       # many commands, one re-route + one save
python vpp_edit.py X.vpp wrap                                  # fit every package around its contents
python vpp_edit.py X.vpp move server.control/event 0 200 --relative   # same-named packages: use a path
```

Layout workflow (no automatic tidy, on purpose: you judge each move). Arrange by layer:
put rows of packages in dependency order (e.g. UI, client control, DAO, server control, entities),
put columns so each class sits between what it uses above and below, and put hub classes
(the ones many classes call) in the middle.
1. `check` lists what's wrong by name: overlapping shapes, lines through shapes, lines running on
   top of each other, labels sitting on boxes, boxes too small for their text.
2. `show` gives the coordinates. Pick moves, and put them in a batch file (one command per line,
   no .vpp path, `#` comments) or in one `move` with several NAME X Y triples.
3. Run them. Lines touching moved shapes are re-routed once at the end. A batch that fails
   part-way saves nothing.
   End the batch with `wrap` after moving classes, so packages follow their contents.
4. `check` again: the count should drop. Then `render --around <the moved names>` and Read
   the PNG to confirm it looks right. Region renders stay small (auto-scaled to 1800px),
   unlike the full 17000px image.
`-d` may be left out when the project has one diagram. Model edits (rename, members, stereotypes,
delete) apply to every diagram that shows the element.

More commands (`vpp_ops.py`; `python vpp_edit.py --help` lists them all):

```
# layout helpers
python vpp_edit.py X.vpp align top User AuditLogEntry           # line up with the first (top|bottom|left|right|middle|center)
python vpp_edit.py X.vpp distribute h UserRole User AuditLogEntry [--gap 80]
python vpp_edit.py X.vpp swap EventType EventStatus
python vpp_edit.py X.vpp route A B --from left --to left [--mid N]   # force one line's sides
python vpp_edit.py X.vpp label-pos A B 0 -20                    # nudge a line's label
# relationships (aggregation/composition: A is the whole; generalization: A extends B)
python vpp_edit.py X.vpp add-relation User Report --kind composition --mult 1 0..* --label owns [--role a b] [--stereotype S]
python vpp_edit.py X.vpp delete-relation User Report [--kind K]
python vpp_edit.py X.vpp reverse User Report
python vpp_edit.py X.vpp set-kind User Report aggregation
python vpp_edit.py X.vpp set-end User Report Report --role reports --mult 0..* [--navigable no]
# notes, classes, members
python vpp_edit.py X.vpp add-note "line one
line two" --on User Report   # placed in the nearest free spot
python vpp_edit.py X.vpp add-class Session --in common.entity/user --stereotype entity --member "- token : String"
python vpp_edit.py X.vpp edit-member Session token "- token : UUID"
python vpp_edit.py X.vpp reorder-members Session expiresAt token
# diagrams
python vpp_edit.py X.vpp rename-diagram OLD NEW
python vpp_edit.py X.vpp duplicate-diagram NAME NEW             # second view, same model elements
python vpp_edit.py X.vpp copy-diagram NAME OTHER.vpp [--as NEW] # into another project, fresh ids
python vpp_edit.py X.vpp export-puml out.puml                   # class / package / use case -> PlantUML
python vpp_edit.py X.vpp sync changed.puml --dry-run            # then without --dry-run: apply puml edits, keep layout
# sequence diagrams (AFTER/FIRST/LAST = message number or label)
python vpp_edit.py X.vpp insert-message "ok" Controller DB "audit(ids)" [--return]
python vpp_edit.py X.vpp wrap-fragment "audit(ids)" "done" opt --guard "auditing on"
# undo (every editing command snapshots first; last 30 kept in %TEMP%/vpp_undo)
python vpp_edit.py X.vpp history
python vpp_edit.py X.vpp undo
```

`sync` matches classes by package path (or by name when unique), adds new classes next to
their neighbours inside their package, updates members/stereotypes/labels/ends, and deletes
what the puml no longer has (`--keep-removed` to keep them). Run `check` after it.
Notes go by the first line of their text (`move "line one" ...`, `delete "line one"`).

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
