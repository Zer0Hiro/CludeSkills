"""Parser / serializer for Visual Paradigm's object definition text format.

Every DEFINITION blob in a .vpp (which is a SQLite database) looks like:

    <id>:<"name" | NULL>:<Type> {
    	key=value;
    	...
    }

Values:
    NULL / T / F / 12 / 1.0           bare tokens
    "text"                            string (\\ and \" escaped, raw newlines allowed)
    <a:b:c>                           reference (address path of ids, may contain $)
    (\n item, \n item \n)             list; items are values or attributes "@key=value;"
    {<nested object>}                 nested object

serialize(parse(text)) == text for every record of real VP 18.1 projects
(checked by tests/roundtrip.py).
"""

BS = "\\"


class Bare:
    """Bare token kept verbatim (numbers, enum words)."""
    __slots__ = ("raw",)

    def __init__(self, raw):
        self.raw = str(raw)

    def __repr__(self):
        return f"Bare({self.raw})"

    def __eq__(self, o):
        return isinstance(o, Bare) and o.raw == self.raw

    def __int__(self):
        return int(float(self.raw))

    def __float__(self):
        return float(self.raw)


class Ref:
    """Reference <path>. path is the raw text between < and >."""
    __slots__ = ("path",)

    def __init__(self, path):
        if isinstance(path, (list, tuple)):
            path = ":".join(path)
        self.path = path

    @property
    def last(self):
        return self.path.split(":")[-1]

    def __repr__(self):
        return f"<{self.path}>"

    def __eq__(self, o):
        return isinstance(o, Ref) and o.path == self.path

    def __hash__(self):
        return hash(self.path)


class Attr:
    """List item of the form @key=value;"""
    __slots__ = ("key", "value")

    def __init__(self, key, value):
        self.key, self.value = key, value

    def __repr__(self):
        return f"@{self.key}={self.value!r}"


class Obj:
    """An object record. fields is an insertion-ordered dict."""

    def __init__(self, id, name, type, fields=None):
        self.id, self.name, self.type = id, name, type
        self.fields = dict(fields or {})

    def get(self, k, d=None):
        return self.fields.get(k, d)

    def __getitem__(self, k):
        return self.fields[k]

    def __setitem__(self, k, v):
        self.fields[k] = v

    def __contains__(self, k):
        return k in self.fields

    def pop(self, k, d=None):
        return self.fields.pop(k, d)

    def __repr__(self):
        return f"Obj({self.id}:{self.name!r}:{self.type}, {len(self.fields)} fields)"


def attrs_get(items, key, default=None):
    """Read @key from an attribute list such as _captionUIModel."""
    if isinstance(items, list):
        for it in items:
            if isinstance(it, Attr) and it.key == key:
                return it.value
    return default


def attrs_set(items, key, value):
    for it in items:
        if isinstance(it, Attr) and it.key == key:
            it.value = value
            return
    items.append(Attr(key, value))


# ---------------------------------------------------------------- parsing
class ParseError(ValueError):
    pass


class _P:
    def __init__(self, s):
        self.s, self.i = s, 0

    def err(self, msg):
        ctx = self.s[max(0, self.i - 60):self.i + 60]
        raise ParseError(f"{msg} at {self.i}: ...{ctx!r}...")

    def ws(self):
        s, i = self.s, self.i
        while i < len(s) and s[i] in " \t\r\n":
            i += 1
        self.i = i

    def expect(self, t):
        if not self.s.startswith(t, self.i):
            self.err(f"expected {t!r}")
        self.i += len(t)

    def until(self, chars):
        s, i = self.s, self.i
        j = i
        while j < len(s) and s[j] not in chars:
            j += 1
        self.i = j
        return s[i:j]

    def string(self):
        self.expect('"')
        s, i = self.s, self.i
        out = []
        while True:
            if i >= len(s):
                self.err("unterminated string")
            c = s[i]
            if c == BS:
                out.append(s[i + 1])
                i += 2
            elif c == '"':
                i += 1
                break
            else:
                out.append(c)
                i += 1
        self.i = i
        return "".join(out)

    def obj(self):
        oid = self.until(":")
        self.expect(":")
        if self.s.startswith("NULL", self.i):
            name = None
            self.i += 4
        else:
            name = self.string()
        self.expect(":")
        typ = self.until(" ")
        self.expect(" {")
        fields = {}
        while True:
            self.ws()
            if self.s.startswith("}", self.i):
                self.i += 1
                break
            k = self.until("=")
            self.expect("=")
            fields[k] = self.value()
            self.expect(";")
        return Obj(oid, name, typ, fields)

    def value(self):
        c = self.s[self.i]
        if c == '"':
            return self.string()
        if c == "<":
            self.i += 1
            p = self.until(">")
            self.expect(">")
            return Ref(p)
        if c == "{":
            self.i += 1
            o = self.obj()
            self.expect("}")
            return o
        if c == "(":
            self.i += 1
            items = []
            self.ws()
            if self.s.startswith(")", self.i):
                self.i += 1
                return items
            while True:
                self.ws()
                if self.s[self.i] == "@":
                    self.i += 1
                    k = self.until("=")
                    self.expect("=")
                    v = self.value()
                    self.expect(";")
                    items.append(Attr(k, v))
                else:
                    items.append(self.value())
                self.ws()
                if self.s[self.i] == ",":
                    self.i += 1
                    continue
                self.expect(")")
                return items
        tok = self.until(";,)\n")
        if tok == "NULL":
            return None
        if tok == "T":
            return True
        if tok == "F":
            return False
        return Bare(tok)


def parse(text):
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8")
    p = _P(text)
    o = p.obj()
    if p.i != len(text):
        p.err("trailing data")
    return o


# ---------------------------------------------------------------- serializing
def _esc(s):
    return '"' + s.replace(BS, BS + BS).replace('"', BS + '"') + '"'


def ser_value(v, ind):
    if v is None:
        return "NULL"
    if v is True:
        return "T"
    if v is False:
        return "F"
    if isinstance(v, Bare):
        return v.raw
    if isinstance(v, bool):
        return "T" if v else "F"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return _esc(v)
    if isinstance(v, Ref):
        return "<" + v.path + ">"
    if isinstance(v, Obj):
        return "{" + ser_obj(v, ind) + "}"
    if isinstance(v, list):
        if not v:
            return "()"
        tabs = "\t" * (ind + 1)
        parts = []
        for it in v:
            if isinstance(it, Attr):
                parts.append(tabs + "@" + it.key + "=" + ser_value(it.value, ind + 1) + ";")
            else:
                parts.append(tabs + ser_value(it, ind + 1))
        return "(\n" + ", \n".join(parts) + "\n" + "\t" * ind + ")"
    raise TypeError(f"cannot serialize {type(v)}: {v!r}")


def ser_obj(o, ind=0):
    name = "NULL" if o.name is None else _esc(o.name)
    tabs = "\t" * (ind + 1)
    body = "".join(f"{tabs}{k}={ser_value(v, ind + 1)};\n" for k, v in o.fields.items())
    return f"{o.id}:{name}:{o.type} {{\n{body}" + "\t" * ind + "}"


def serialize(o):
    return ser_obj(o, 0)


# ---------------------------------------------------------------- helpers
def color(r, g, b, a=255):
    return [Bare(r), Bare(g), Bare(b), Bare(a)]
