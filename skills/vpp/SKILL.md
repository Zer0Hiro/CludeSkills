---
name: vpp
description: Create or update Visual Paradigm (.vpp) diagrams without opening Visual Paradigm — convert a PlantUML (.puml) use case, package, class, sequence or activity (swimlane) diagram into a native, editable VP diagram by writing the .vpp file directly, edit existing .vpp diagrams (rename, add/remove class members, move/resize/recolour shapes, re-route lines), then render to PNG to check. Use when the user wants a puml turned into a VP diagram, a diagram added to / replaced in a .vpp, a change made to a .vpp, or to see what is inside a .vpp.
---

# vpp — PlantUML → Visual Paradigm, headless

A `.vpp` is SQLite. These scripts write real VP elements and shapes into it, so the result is a
normal, editable VP diagram. Scripts are in `scripts/` (Python 3, stdlib only); run them from there.
Internals, the list of what converts, format rules and limits: `REFERENCE.md` (read only if needed).

## Rules
- VP must have the file closed (no `X.vpp.lck`). If it is open, ask the user to close it; never delete the lock.
- Pass `--backup` for files you did not create.
- The output is the .vpp. PNGs are only for checking. Scratch files go in the scratchpad.
- Never use VP's PlantUML import plugin. Keep lines at 90 degrees.

## Workflow (keep the number of steps small)

1. **Convert** (one command, .puml or .spec.json accepted):
   ```
   python spec2vpp.py path/X.puml --out NEW.vpp
   python spec2vpp.py path/X.puml --into EXISTING.vpp --replace --backup
   ```
2. **Look once**: `python vpp_edit.py F.vpp check` and `python vpp_edit.py F.vpp render out.png`
   (big diagrams: `--scale 0.4`). Read the PNG. Judge by eye; the `check` count is a hint, not a goal.
3. **Plan all changes first**, from that one render and `show` (coordinates). Write every move
   into ONE batch file (one command per line, no .vpp path, `#` comments). Order: moves/resizes →
   `wrap` (class: packages) or `fit-lanes` / `decision-text` (activity) → forced `route` / `label-pos`
   (batch runs these two after its final re-route, so they stick).
4. **Apply once**: `python vpp_edit.py F.vpp batch plan.txt` (one reroute, one save; fails = nothing saved).
5. **Verify once**: `check`, then `render --around A B` or `--box X Y W H` on the changed parts only.
   If something is still off, write a small second batch. Do not tweak one command at a time.

## vpp_edit.py commands (`python vpp_edit.py --help` lists all)

```
list | show [-d D] | members C | check | render out.png [--around A B | --box X Y W H] [--scale S]
batch plan.txt | history | undo
move A X Y [B X Y ...] [--relative]   resize A W H   fit   align top|left|... A B..   distribute h|v A B.. [--gap N]
swap A B   reroute [A..]   route A B --from S --to S [--mid N]   label-pos A B DX DY   label A B "text"
rename OLD NEW   delete A   color A "#hex" [--border]   wrap   package-name tab|body
add-member C "- x : int"   remove-member C x   edit-member C x "- x : long"   reorder-members C a b
set-stereotype C S [--remove]   set-abstract C on|off   add-class N --in pkg/path [--stereotype S] [--member ..]
add-relation A B --kind K [--mult 1 0..*] [--label L]   delete-relation A B   reverse A B   set-kind A B K
set-end A B END [--role r] [--mult m] [--navigable no]   add-note "text" --on A B
rename-diagram O N   duplicate-diagram D N   copy-diagram D OTHER.vpp [--as N]
export-puml out.puml   sync changed.puml [--dry-run]      # apply puml edits, keep layout
fit-lanes [--gap 20]                                       # activity: shrink swimlanes to content
decision-text                                              # activity: question text inside the diamonds
insert-message AFTER FROM TO "label" [--return]   wrap-fragment FIRST LAST opt|alt|loop.. [--guard G]
```

Names: globs work (`"*Screen"`), packages by path (`server.control/event`), notes by their first line.
Duplicate names (e.g. two `MergeNode`s) are ambiguous: use a path or set the position with
`vpp_ops.set_abs` in a short Python snippet.

## Layout tips
- Bad layout from conversion: fix the puml first (order, `-[hidden]->`, `left to right direction`) and reconvert.
- Class diagrams: rows by layer (UI, control, DAO, entity), hub classes in the middle.
- Activity diagrams: put each lane's nodes in one column, then `fit-lanes --gap 20`; notes above the flow, not beside it.
- Coordinates must be ints (floats break VP's render).
