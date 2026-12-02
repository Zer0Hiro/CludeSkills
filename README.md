# CludeSkills

| Skill | What it does |
|---|---|
| **tldr4me** | Turns an assignment, lab, task sheet or project files into a short, visual guide published as an HTML artifact. Part 1 "Understand it" explains the topic; Part 2 "Do it" lists the tasks, setup and a checklist. |
| **vpp** | Creates and edits Visual Paradigm `.vpp` diagrams without opening Visual Paradigm. Converts PlantUML use case, package, class, sequence and activity diagrams into native, editable VP diagrams, and edits existing `.vpp` files: move, recolour, re-route lines, add classes, relations and notes, sync from a changed puml, export to puml, undo. |
| **pstack** ([upstream](https://github.com/michael-denyer/pstack-claude)) | Workflow skills, agents and principles for higher-quality agent coding (`/poteto-mode`, `/tdd`, `/architect`, `/interrogate`, reviews and more). By Lauren Tan (poteto), Claude Code port by Michael Denyer. MIT. |

## Install tldr4me

**Option A: as a plugin** (updates with `/plugin`)

Inside Claude Code:

```
/plugin marketplace add Zer0Hiro/CludeSkills
/plugin install cludeskills@cludeskills
```

Use it with `/cludeskills:tldr4me`, or just ask "explain this task to me" / "make me a guide for this lab".

**Option B: as a plain skill**

```bash
git clone https://github.com/Zer0Hiro/CludeSkills.git
mkdir -p ~/.claude/skills
cp -r CludeSkills/skills/tldr4me ~/.claude/skills/
```

Use it with `/tldr4me`.

tldr4me publishes its guide with Claude's artifacts tool, so that tool must be available in your session.

## Install vpp

**Option A: as a plugin.** Install the cludeskills plugin as shown for tldr4me above. Then use `/cludeskills:vpp`, or just ask "turn this puml into a VP diagram".

**Option B: as a plain skill**

```bash
git clone https://github.com/Zer0Hiro/CludeSkills.git
mkdir -p ~/.claude/skills
cp -r CludeSkills/skills/vpp ~/.claude/skills/
```

Use it with `/vpp`.

vpp needs Python 3. Close the `.vpp` in Visual Paradigm before editing it. Rendering to PNG (to check a diagram) needs Visual Paradigm installed. See [skills/vpp/SKILL.md](skills/vpp/SKILL.md) for all commands.

## Install pstack

pstack is not copied here; install it from its own repo. Inside Claude Code:

```
/plugin marketplace add michael-denyer/pstack-claude
/plugin install pstack@pstack-claude
```

Then type `/poteto-help` to get started.

## Install everything at once

```
/plugin marketplace add Zer0Hiro/CludeSkills
/plugin install cludeskills@cludeskills
/plugin marketplace add michael-denyer/pstack-claude
/plugin install pstack@pstack-claude
```

Restart Claude Code (or run `/reload-plugins`) if the new skills don't show up.

## License

MIT, see [LICENSE](LICENSE). pstack has its own MIT license in its repo.
