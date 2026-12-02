"""PlantUML sequence diagram -> spec (own layout; PlantUML is only used to validate the syntax).

Supported: participant/actor/boundary/control/entity/database/collections/queue (with `as`,
<<stereotypes>>), messages -> --> ->> <- <-- (also [-> and ->] for found/lost), self messages,
`++` / `--` / `**` shorthands, activate/deactivate/destroy, create, return, autonumber,
alt/else, opt, loop, par, break, critical, group ... end, notes (left/right/over, one-line or block),
title.  Skipped: == separators ==, ..., |||, delays, boxes, skinparam.

Spec:
 {"diagram": {"type": "sequence", "name", "autonumber"},
  "participants": [{id, name, kind, stereotypes, x, y, w, h(head), line_end, created}],
  "messages": [{id, from, to, label, kind (call|return|create|self|found|lost), async, y,
                x1, x2, from_act, to_act, seq}],
  "activations": [{id, participant, parent, x, y, w, h}],
  "fragments": [{id, operator, x, y, w, h, covered, operands: [{guard, y, h, messages}]}],
  "notes": [{text, x, y, w, h}]}
"""
import re
import sys

KINDS = ("participant", "actor", "boundary", "control", "entity", "database", "collections", "queue")
FRAG_OPS = {"alt", "opt", "loop", "par", "break", "critical", "group", "neg", "strict", "seq",
            "assert", "ignore", "consider"}
HEAD_H = 40
MSG_GAP = 34
SELF_EXTRA = 22
CHAR_W = 6.8


def unq(s):
    return s[1:-1] if s and len(s) > 1 and s[0] == '"' and s[-1] == '"' else s


def clean(t):
    t = (t or "").replace("\\n", "\n")
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\*\*(.*?)\*\*|//(.*?)//|__(.*?)__",
                  lambda m: next(g for g in m.groups() if g is not None), t).strip()


PART = re.compile(r'^(' + "|".join(KINDS) + r')\s+("[^"]+"|[^\s<#]+)(?:\s+as\s+("[^"]+"|[^\s<#]+))?(.*)$')
MSG = re.compile(r'^(?P<a>\[|"[^"]+"|[\w.$]+)?\s*(?P<arrow>(?:[ox]?<<?|[ox]?[\\/]{1,2})?-{1,2}(?:\[[^\]]*\])?(?:>>?[ox]?|[\\/]{1,2}[ox]?|[ox])?)'
                 r'\s*(?P<b>\]|"[^"]+"|[\w.$]+)?\s*(?P<mods>(?:\+\+|--|\*\*|!!)\s*)*(?::\s*(?P<text>.*))?$')


class Seq:
    def __init__(self):
        self.parts = {}      # id -> participant
        self.order = []
        self.events = []     # ordered events

    def part(self, pid, name=None, kind="participant", stereo=None):
        if pid not in self.parts:
            self.parts[pid] = {"id": pid, "name": name or pid, "kind": kind, "stereotypes": stereo or []}
            self.order.append(pid)
        return self.parts[pid]


def parse(src):
    sq = Seq()
    lines = src.splitlines()
    i = 0
    title = None
    autonumber = False
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if not s or s.startswith("'") or s.startswith("@") or s.startswith("!") or s.startswith("skinparam") \
                or s.startswith("hide") or s.startswith("show") or s in ("...", "|||") or s.startswith("=="):
            continue
        if s.startswith("title"):
            title = clean(s[5:].strip())
            continue
        if s.startswith("autonumber"):
            autonumber = True
            continue
        m = PART.match(s)
        if m:
            kind, first, second, rest = m.groups()
            if second:
                if first.startswith('"') or not second.startswith('"'):
                    name, pid = unq(first), unq(second)
                else:
                    name, pid = unq(second), unq(first)
            else:
                name = pid = unq(first)
            st = re.findall(r"<<\s*([^>]+?)\s*>>", rest)
            p = sq.part(pid, clean(name), kind, st)
            p["name"], p["kind"], p["stereotypes"] = clean(name), kind, st
            continue
        m = re.match(r"^create\s+(?:(" + "|".join(KINDS) + r")\s+)?(\S+)", s)
        if m:
            pid = unq(m.group(2))
            sq.part(pid, pid, m.group(1) or "participant")
            sq.events.append({"t": "create", "p": pid})
            continue
        m = re.match(r"^(activate|deactivate|destroy)\s+(\S+)", s)
        if m:
            sq.events.append({"t": m.group(1), "p": unq(m.group(2))})
            continue
        m = re.match(r"^return\b\s*(.*)$", s)
        if m:
            sq.events.append({"t": "return", "text": clean(m.group(1))})
            continue
        m = re.match(r"^(else)\b\s*(.*)$", s)
        if m:
            sq.events.append({"t": "else", "guard": clean(m.group(2))})
            continue
        m = re.match(r"^(\w+)\b\s*(.*)$", s)
        if m and m.group(1) in FRAG_OPS:
            sq.events.append({"t": "frag", "op": m.group(1), "guard": clean(m.group(2))})
            continue
        if s == "end" or re.match(r"^end\s*$", s):
            sq.events.append({"t": "end"})
            continue
        m = re.match(r"^(?:h|r)?note\s+(left|right|over)\s*(?:of\s+)?([^:]*?)\s*(?::\s*(.*))?$", s)
        if m:
            side, who, text = m.group(1), m.group(2), m.group(3)
            if text is None:
                body = []
                while i < len(lines) and not re.match(r"^\s*end\s*h?r?note", lines[i]):
                    body.append(lines[i].strip())
                    i += 1
                i += 1
                text = "\n".join(body)
            whos = [unq(w.strip()) for w in who.split(",") if w.strip()]
            sq.events.append({"t": "note", "side": side, "who": whos, "text": clean(text)})
            continue
        if re.match(r"^(box|end box|newpage|ref|delay)\b", s):
            continue
        m = MSG.match(s)
        if m and m.group("arrow") and (m.group("a") or m.group("b")):
            a, b, arrow = m.group("a"), m.group("b"), m.group("arrow")
            mods = re.findall(r"\+\+|--|\*\*|!!", s[m.start("mods"):m.end("mods")] if m.group("mods") else "")
            reverse = arrow.lstrip("ox").startswith("<") or arrow.lstrip("ox").startswith("\\") and not arrow.endswith(">")
            dashed = "--" in re.sub(r"\[[^\]]*\]", "", arrow)
            asyn = ">>" in arrow or "<<" in arrow or "//" in arrow or "\\\\" in arrow
            a = unq(a) if a else None
            b = unq(b) if b else None
            if reverse:
                a, b = b, a
            ev = {"t": "msg", "a": a, "b": b, "dashed": dashed, "async": asyn,
                  "text": clean(m.group("text")), "mods": mods}
            for pid in (a, b):
                if pid not in (None, "[", "]"):
                    sq.part(pid)
            sq.events.append(ev)
            continue
        print(f"warning: unsupported sequence line skipped: {s}", file=sys.stderr)
    return sq, title, autonumber


def layout(sq, name, autonumber):
    explicit = any(e["t"] in ("activate", "deactivate") or (e["t"] == "msg" and e["mods"]) for e in sq.events)
    order = sq.order
    idx = {p: k for k, p in enumerate(order)}
    parts = [sq.parts[p] for p in order]
    for p in parts:
        label = [p["name"]] + [f"<<{t}>>" for t in p["stereotypes"]]
        if p["kind"] in ("database", "collections", "queue"):
            label.append(f"<<{p['kind']}>>")
        p["w"] = max(80, round(max(len(t) for t in label) * 7.6 + 24))
        if p["kind"] == "actor":
            p["w"] = max(40, round(len(p["name"]) * 7 + 10))
    # horizontal spacing: centres far enough apart for labels
    cx = []
    x = 40 + parts[0]["w"] / 2 if parts else 40
    for k, p in enumerate(parts):
        if k:
            x += parts[k - 1]["w"] / 2 + 45 + p["w"] / 2
        cx.append(x)
    for e in sq.events:
        if e["t"] != "msg":
            continue
        lw = max([len(t) for t in (e["text"] or "").split("\n")] + [0]) * CHAR_W + 40
        a, b = e["a"], e["b"]
        if a in idx and b in idx:
            i, j = sorted((idx[a], idx[b]))
            if i == j:
                j = i + 1
                if j >= len(cx):
                    continue
            need = lw - (cx[j] - cx[i])
            if need > 0:
                for k in range(j, len(cx)):
                    cx[k] += need
    for p, c in zip(parts, cx):
        p["x"] = round(c - p["w"] / 2)
        p["cx"] = c

    y = HEAD_H + 40 + 30
    messages, acts, frags, notes = [], [], [], []
    stacks = {p: [] for p in order}          # open activations per participant
    callstack = []                            # (caller, callee) for `return`
    frag_stack = []
    created_y = {}
    seqno = [0]
    first_y = None

    def open_act(pid, at):
        st = stacks[pid]
        a = {"id": f"act{len(acts)}", "participant": pid, "parent": st[-1]["id"] if st else None,
             "depth": len(st), "y": at, "end": None}
        acts.append(a)
        st.append(a)
        return a

    def close_act(pid, at):
        st = stacks.get(pid)
        if st:
            a = st.pop()
            a["end"] = max(at, a["y"] + 16)

    def act_x(pid, side):
        st = stacks.get(pid)
        c = sq.parts[pid]["cx"]
        if st:
            d = st[-1]["depth"]
            left = c - 4 + 4 * d
            return left if side < 0 else left + 8
        return c

    pending_create = set()
    for e in sq.events:
        t = e["t"]
        if t == "create":
            pending_create.add(e["p"])
        elif t == "activate":
            if e["p"] in stacks:
                last = messages[-1] if messages else None
                na = open_act(e["p"], (last["y"] if last else y))
                if last is not None and last["to"] == e["p"] and last["kind"] in ("call", "create", "return"):
                    # `A -> B` then `activate B`: the message lands on the new activation
                    last["to_act"] = na["id"]
                    if last["from"] is not None and last.get("x2") is not None:
                        towards = 1 if sq.parts[e["p"]]["cx"] > sq.parts[last["from"]]["cx"] else -1
                        last["x2"] = act_x(e["p"], -towards)
        elif t == "deactivate":
            if e["p"] in stacks:
                close_act(e["p"], (messages[-1]["y"] if messages else y))
        elif t == "destroy":
            if e["p"] in stacks:
                while stacks[e["p"]]:
                    close_act(e["p"], y)
                sq.parts[e["p"]]["end"] = y
        elif t == "frag":
            f = {"id": f"frag{len(frags)}", "operator": e["op"], "y": y - 12, "covered": set(),
                 "operands": [{"guard": e["guard"], "y": y - 12, "messages": []}], "inner": []}
            if frag_stack:
                frag_stack[-1]["inner"].append(f)
            frags.append(f)
            frag_stack.append(f)
            y += 30
        elif t == "else" and frag_stack:
            f = frag_stack[-1]
            f["operands"].append({"guard": e["guard"], "y": y - 12, "messages": []})
            y += 26
        elif t == "end" and frag_stack:
            f = frag_stack.pop()
            f["end"] = y - 6
            y += 16
            if frag_stack:
                frag_stack[-1]["covered"] |= f["covered"]
        elif t == "note":
            lines = e["text"].split("\n")
            w = max(60, max(len(s) for s in lines) * CHAR_W + 20)
            h = 16 * len(lines) + 12
            who = [w_ for w_ in e["who"] if w_ in sq.parts] or order[:1]
            c = sq.parts[who[0]]["cx"]
            if e["side"] == "right":
                x0 = c + 16
            elif e["side"] == "left":
                x0 = c - 16 - w
            else:
                c2 = sq.parts[who[-1]]["cx"]
                x0 = min(c, c2) - 30
                w = max(w, abs(c2 - c) + 60)
            notes.append({"text": e["text"], "x": round(x0), "y": round(y - 14), "w": round(w), "h": round(h)})
            y += h + 6
        elif t in ("msg", "return"):
            if t == "return":
                if not callstack:
                    continue
                caller, callee = callstack.pop()
                e = {"a": callee, "b": caller, "dashed": True, "async": False, "text": e["text"], "mods": ["--"]}
            a, b = e["a"], e["b"]
            kind = "call"
            if a in (None, "["):
                kind, a = "found", None
            if b in (None, "]"):
                kind, b = "lost", None
            if kind == "call":
                if a == b:
                    kind = "self"
                elif e["dashed"]:
                    kind = "return"
            if b in pending_create or "**" in e["mods"]:
                kind = "create"
                pending_create.discard(b)
                created_y[b] = y
            if first_y is None:
                first_y = y
            seqno[0] += 1
            msg = {"id": f"m{len(messages)}", "from": a, "to": b, "label": e["text"], "kind": kind,
                   "async": e["async"], "y": y, "seq": str(seqno[0])}
            # activations
            if a is not None:
                if not stacks[a] and kind in ("call", "self", "create") and not explicit and callstack == [] and False:
                    pass
                msg["from_act"] = stacks[a][-1]["id"] if stacks[a] else None
            if kind == "self":
                msg["x1"] = act_x(a, +1)
                if not explicit or "++" in e["mods"]:
                    na = open_act(a, y + SELF_EXTRA - 4)
                    na["end"] = y + SELF_EXTRA + 12
                    stacks[a].pop()
                    msg["to_act"] = na["id"]
                    msg["x2"] = act_x(a, +1) + 4 if stacks[a] else sq.parts[a]["cx"] + 4
                else:
                    msg["x2"] = msg["x1"]
                callstack_push = False
            else:
                callstack_push = kind in ("call", "create") and a is not None and b is not None
                towards = 1 if (b is None or (a is not None and sq.parts[b]["cx"] > sq.parts[a]["cx"])) else -1
                if a is not None:
                    msg["x1"] = act_x(a, towards)
                if b is not None:
                    if kind in ("call",) and (not explicit or "++" in e["mods"]):
                        open_act(b, y)
                    elif explicit and "++" in e["mods"]:
                        open_act(b, y)
                    msg["to_act"] = stacks[b][-1]["id"] if stacks[b] else None
                    msg["x2"] = act_x(b, -towards) if kind != "create" else None
                if kind == "return" and a is not None:
                    if not explicit:
                        close_act(a, y)
                    if callstack and callstack[-1] == (b, a):
                        callstack.pop()
                if "--" in e["mods"] and a is not None and explicit and kind != "return":
                    close_act(a, y)
                if "--" in e["mods"] and explicit and kind == "return" and a is not None:
                    close_act(a, y)
            if callstack_push:
                callstack.append((a, b))
            for f in frag_stack:
                f["covered"] |= {p for p in (a, b) if p}
            if frag_stack:
                frag_stack[-1]["operands"][-1]["messages"].append(msg["id"])
            messages.append(msg)
            y += MSG_GAP + (SELF_EXTRA if kind == "self" else 0) + 14 * (len((e["text"] or "").split("\n")) - 1)
    end_y = y + 10
    for pid in order:
        while stacks[pid]:
            close_act(pid, end_y - 10)
    # activations without a return (auto mode): end them at the callee's last outgoing message
    for a in acts:
        if a["end"] is None:
            a["end"] = a["y"] + 16
    for a in acts:
        a["x"] = round(sq.parts[a["participant"]]["cx"] - 4 + 4 * a["depth"])
        a["w"] = 8
        a["h"] = round(max(a["end"] - a["y"], 12))
        a["y"] = round(a["y"])
        for k in ("end", "depth"):
            a.pop(k, None)
    # fragments: cover the involved lifelines (plus a margin), nest inside parents
    for f in frags:
        cov = f["covered"] or set(order[:1])
        xs = [sq.parts[p]["cx"] for p in cov]
        x0, x1 = min(xs) - 60, max(xs) + 60
        for g in f["inner"]:
            x0, x1 = min(x0, g["x"] - 12), max(x1, g["x"] + g["w"] + 12)
        f["x"], f["w"] = round(x0), round(x1 - x0)
        f["h"] = round(f.get("end", end_y) - f["y"])
        f["covered"] = sorted(cov, key=lambda p: idx[p])
        ops = f["operands"]
        for k, o in enumerate(ops):
            o_end = ops[k + 1]["y"] if k + 1 < len(ops) else f["y"] + f["h"]
            o["y"] = round(o["y"] + (17 if k == 0 else 0))
            o["h"] = round(o_end - o["y"])
        f.pop("inner", None)
        f.pop("end", None)
        f["y"] = round(f["y"])
    for f in reversed(frags):  # outer fragments must contain inner ones (process inner first)
        pass
    for m in messages:
        m["y"] = round(m["y"])
        for k in ("x1", "x2"):
            if m.get(k) is not None:
                m[k] = round(m[k])
    out_parts = []
    for p in parts:
        top = created_y.get(p["id"], None)
        q = {"id": p["id"], "name": p["name"], "kind": p["kind"], "stereotypes": p["stereotypes"],
             "x": p["x"], "y": round(top - HEAD_H / 2) if top is not None else 40, "w": p["w"], "h": HEAD_H,
             "line_end": round(p.get("end", end_y + 20))}
        if top is not None:
            q["created"] = True
        out_parts.append(q)
    return {"diagram": {"type": "sequence", "name": name, "autonumber": autonumber},
            "participants": out_parts, "messages": messages, "activations": acts,
            "fragments": frags, "notes": notes}


def sequence_spec(src, name):
    sq, title, autonumber = parse(src)
    return layout(sq, name, autonumber)
