"""Check parse/serialize is byte-exact on every definition in the given .vpp files.

usage: python roundtrip.py a.vpp [b.vpp ...]
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vppformat import parse, serialize  # noqa: E402

QUERIES = [
    ("MODEL_ELEMENT", "select ID, DEFINITION from MODEL_ELEMENT"),
    ("DIAGRAM_ELEMENT", "select ID, DEFINITION from DIAGRAM_ELEMENT"),
    ("DIAGRAM", "select ID, DEFINITION from DIAGRAM"),
    ("PROJECT_INFO", "select ID, DEFINITION from PROJECT_INFO"),
    ("ROOTS", "select ID, ROOT_MODEL_ELEMENTS_DEFINITION from PROJECT_INFO"),
    ("DIAGRAMS", "select ID, DIAGRAMS_DEFINITION from PROJECT_INFO"),
]

bad = 0
for f in sys.argv[1:]:
    con = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
    n = 0
    for table, q in QUERIES:
        for rid, d in con.execute(q):
            if d is None:
                continue
            text = d.decode("utf-8") if isinstance(d, bytes) else d
            n += 1
            try:
                out = serialize(parse(text))
            except Exception as e:  # noqa: BLE001
                bad += 1
                print(f"PARSE FAIL {f} {table} {rid}: {e}")
                continue
            if out != text:
                bad += 1
                i = next((k for k in range(min(len(out), len(text))) if out[k] != text[k]), min(len(out), len(text)))
                print(f"MISMATCH {f} {table} {rid} at {i}: {text[i-40:i+40]!r} vs {out[i-40:i+40]!r}")
    print(f"{f}: {n} definitions checked")
print("OK" if not bad else f"{bad} failures")
sys.exit(1 if bad else 0)
