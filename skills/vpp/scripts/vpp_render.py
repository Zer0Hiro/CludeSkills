"""Render diagrams of a .vpp to PNG/SVG with Visual Paradigm's headless exporter.

This is the verification step: if VP can open the project and draw the diagram,
the file is valid. The GUI does not need to be open (it must not have the same
file open, though - VP locks it).

usage: python vpp_render.py PROJECT.vpp OUT_DIR [--diagram NAME ...] [--type png|svg|pdf|jpg]
       env VP_HOME overrides the install dir (default: newest C:/Program Files/Visual Paradigm*)
"""
import argparse
import glob
import os
import sqlite3
import subprocess
import sys
import tempfile


def vp_home():
    if os.environ.get("VP_HOME"):
        return os.environ["VP_HOME"]
    cands = sorted(glob.glob(r"C:\Program Files\Visual Paradigm*")) + \
        sorted(glob.glob("/Applications/Visual Paradigm*.app/Contents/Resources/app"))
    if not cands:
        sys.exit("Visual Paradigm install not found; set VP_HOME")
    return cands[-1]


EXT = {"png_with_background": "png", "png": "png", "jpg": "jpg", "svg": "svg", "pdf": "pdf"}


def safe(name):
    return "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip() or "diagram"


def render(project, out_dir, diagrams=None, typ="png_with_background", timeout=600):
    """Export each diagram to out_dir/<name>.<ext>. Returns (files, vp_messages)."""
    project, out_dir = os.path.abspath(project), os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    if not diagrams:
        con = sqlite3.connect(f"file:{project}?mode=ro", uri=True)
        diagrams = [n for (n,) in con.execute("select NAME from DIAGRAM where DIAGRAM_TYPE != 'UseCaseDescriptionDiagram'")]
        con.close()
    files, msgs = [], []
    for name in dict.fromkeys(diagrams):
        # With a single diagram VP writes straight to the -out path, so give it a file name.
        target = os.path.join(out_dir, safe(name) + "." + EXT.get(typ, "png"))
        if os.path.exists(target):
            os.remove(target)
        m = _export(project, target, [name], typ, timeout)
        msgs += m
        if os.path.isfile(target):
            files.append(target)
        else:
            msgs.append(f"diagram {name!r}: no image produced")
    return files, msgs


def _export(project, out, diagrams, typ, timeout):
    home = vp_home()
    lst = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    lst.write("\n".join(diagrams) + "\n")
    lst.close()
    sep = ";" if os.name == "nt" else ":"
    jars = [".", "../lib/vpplatform.jar", "../lib/jniwrap.jar", "../lib/winpack.jar",
            "../ormlib/orm.jar", "../ormlib/orm-core.jar"] + sorted(
        os.path.relpath(p, os.path.join(home, "bin")) for p in glob.glob(os.path.join(home, "lib", "lib*.jar")))
    java = os.path.join(home, "jre", "bin", "java.exe" if os.name == "nt" else "java")
    cmd = [java, "-Xmx1536m", "-Djava.awt.headless=true", "-cp", sep.join(jars),
           "com.vp.cmd.ExportDiagramImage", "-project", project, "-out", out,
           "-type", typ, "-diagram", "@" + lst.name]
    r = subprocess.run(cmd, cwd=os.path.join(home, "bin"), capture_output=True, text=True, timeout=timeout)
    os.unlink(lst.name)
    log = (r.stdout or "") + (r.stderr or "")
    noise = ("WARNING:", "getLicenseKey", "getVerifiedLicenseKey", "start startup", "finish startup",
             "[Key-Mapping]", "Opening Project")
    return [ln for ln in log.splitlines() if ln.strip() and not ln.startswith(noise)]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("out_dir")
    ap.add_argument("--diagram", action="append")
    ap.add_argument("--type", default="png_with_background")
    a = ap.parse_args()
    files, msgs = render(a.project, a.out_dir, a.diagram, a.type)
    for m in msgs:
        print("vp:", m)
    for f in files:
        print(f"{os.path.getsize(f):>9}  {f}")
    if not files:
        sys.exit("no output - VP could not open/draw the project (see messages above)")
