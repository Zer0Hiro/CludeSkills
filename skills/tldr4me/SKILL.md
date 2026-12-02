---
name: tldr4me
description: Turn an assignment, lab, task sheet or set of course/project files into a short, visual, two-part guide published as an HTML artifact. Part 1 "Understand it" explains the topic; Part 2 "Do it" lists the tasks, setup and a checklist. Use for /tldr4me, "explain this task to me", "what do I have to do", "make me a guide for this lab/assignment".
---

# tldr4me

Make a **short, visual explainer page** for a task the user has to do. The user prefers diagrams and TL;DR lines over prose. Keep it brief.

## 1. Read the material first

- Find every relevant file in the working directory: PDFs (`pdftotext -layout file.pdf -`), README/docs, task lists, requirements/spec, starter code, templates.
- Work out three things: what the topic or tool is, why it is used, and exactly what the user must hand in (tasks, files, rules, "done" criteria).
- Note facts about the user's environment that change the instructions, such as the OS (give Linux commands when the material assumes Windows) and installed versions.
- Give hints, not finished solutions. Don't do the graded work inside the guide.

## 2. Page structure (HTML artifact, not a Docs doc)

Publish with the Artifact tool (run `quickstart` with `intent: "other"` first). Follow the layout of `example.html` in this folder, a finished example made for a Robot Framework lab:

1. **Hero:** the title, plus one bold `TL;DR:` sentence saying what the user will do overall.
2. **Part 1 · Understand it:** a full-width **blue** background band (`--p1`).
   - What it is: a TL;DR line, then 3 short bullets and a compact table of key terms.
   - How it works: a diagram of the flow or lifecycle.
   - Why we use it: a TL;DR line, a short comparison table with what the user already knows, and a diagram of the architecture or structure.
3. **Part 2 · Do it:** a full-width **orange** background band (`--p2`).
   - A roadmap diagram of all the tasks, grouped into phases, with arrows showing which task depends on which.
   - The rules or spec as a TL;DR line, max 4 bullets, and a diagram of a worked example (e.g. a calculation).
   - The tasks as small numbered cards, 1 or 2 lines each, with code snippets only where they help.
   - A tricky task gets its own diagram beside it.
   - Setup commands in a `<pre>` block, plus a table of run commands.
   - A checklist of tickable checkboxes, saved to `localStorage` inside try/catch.

## 3. Style rules

- Every section starts with a `.tldr` line: one sentence, bold, with a colored left border.
- Text is minimal: bullets under 20 words, no intro or recap paragraphs, nothing said twice. If a diagram shows something, don't repeat it in prose.
- Sections are 2-column grids (text beside its diagram) that stack below 760px.
- Diagrams are inline SVG with a `viewBox`, using only CSS variables for colors (works in light and dark). Code inside SVG text gets `style="white-space:pre"`.
- Fonts: Archivo (wide, 800) for headings, Inter for text, JetBrains Mono for code.
- Color meaning: blue = understand, orange = do, green = pass/accepted, red = fail/rejected, amber = warning or a bug hint.
- Must work at 400px wide. Wrap tables in `.scroll`.

## 4. Reply

Afterwards, tell the user in 2 to 4 lines: the link, what is in each part, and anything you couldn't find in the material (e.g. what to submit).
