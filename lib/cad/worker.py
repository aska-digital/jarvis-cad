"""Runs inside freecadcmd, never on its own: command.py writes request.json, this answers in result.json.

FreeCAD exits with 0 whatever happens, and runs a script a second time if it raises, so every
problem is caught here and reported in the result.
"""
import json
import os
import sys
import time
import traceback
from math import dist

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from cad import sizes  # noqa: E402
from cad.model import V, Model, solids  # noqa: E402
from cad.sheet import POINTS, Box, Sheet  # noqa: E402
from cad.templates import TEMPLATES  # noqa: E402

# What points right and what points up on the page, seen from each side.
SIDES = {"front": (V(1, 0, 0), V(0, 0, 1)), "right": (V(0, 1, 0), V(0, 0, 1)), "side": (V(0, 0, -1), V(0, 1, 0)),
         "top": (V(1, 0, 0), V(0, 1, 0)), "bottom": (V(1, 0, 0), V(0, -1, 0))}
PLY_ON_PAPER = 2.6  # points
COLOURS = {"concrete": 0xC8C8C8FF, "wrap": 0x1F3A52FF, "lap": 0x4D7EA8FF, "steel": 0x9AA5B1FF}  # in FreeCAD: red, green, blue, and FF for solid


# ---- cad make

def make(work, job):
    template, given = TEMPLATES[job["template"]], job["sizes"]
    rows = [(size.name, sizes.cell(given[size.key], size.unit, job["system"]) if size.unit != "count" else str(given[size.key]), size.label)
            for size in template.sizes if size.key in given]
    model = Model("Detail", rows)
    parts = template.build(model, given)
    model.doc.recompute()
    wanted = [o for group in parts.values() for o in group]
    if {o.Name for o in solids(model.doc)} != {o.Name for o in wanted} or not healthy(wanted):
        raise RuntimeError("FreeCAD could not make a sound solid from these sizes")
    if template.material == "steel" and holes_in(wanted, given["hole"]) != template.count(given) + (given.get("bore") == given["hole"]):
        raise RuntimeError("the model does not have the number of holes that was asked for")
    model.doc.Label, model.doc.Comment = job["file"], job["title"] + ". Change the values in Params. Not for construction until checked by the engineer of record."
    for o in model.doc.Objects:
        o.Visibility = o in wanted
    volumes = {name: sum(o.Shape.Volume for o in group) for name, group in parts.items()}
    quantities = template.quantities(given, volumes, job["system"])
    base = os.path.join(work, job["file"])
    model.doc.saveAs(base + ".FCStd")
    dress(base + ".FCStd", parts)
    import Import
    Import.export(wanted, base + ".step")

    sheet = Sheet(lambda look, cut: project(parts, look, cut), given, job["system"], job["paper"])
    if template.material == "frp":
        thicken(model, template, given, job)
        sheet.note("Fabric thickness is drawn larger than it is.")
    template.draw(sheet, given)
    for note in template.notes:
        sheet.note(note)
    sheet.finish(job["title"], job["job"], job["date"], job["file"], job["table"], quantities)
    with open(base + ".svg", "w", encoding="utf-8") as f:
        f.write(sheet.svg())
    App.closeDocument(model.doc.Name)
    return {"quantities": quantities}


def dress(path, parts):
    """Without its window, FreeCAD saves no looks, and then opens the file with everything hidden.
    So add them: the finished parts shown and coloured, seen from a corner."""
    import zipfile
    shown = "".join(f'<ViewProvider name="{o.Name}" expanded="0"><Properties Count="2" TransientCount="0">'
                    '<Property name="Visibility" type="App::PropertyBool"><Bool value="true"/></Property>'
                    f'<Property name="ShapeColor" type="App::PropertyColor"><PropertyColor value="{COLOURS[name]}"/></Property>'
                    '</Properties></ViewProvider>' for name, group in parts.items() for o in group)
    box = App.BoundBox()
    for o in (o for group in parts.values() for o in group):
        box.add(o.Shape.BoundBox)
    far = box.DiagonalLength
    x, y, z = box.Center + V(1, -1, 1).normalize() * far
    camera = (f"OrthographicCamera {{ viewportMapping ADJUST_CAMERA position {x} {y} {z} orientation 0.7429 0.3077 0.5945 1.2171 "
              f"nearDistance {far * .01} farDistance {far * 2} aspectRatio 1 focalDistance {far} height {far} }}")
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as file:
        file.writestr("GuiDocument.xml", f"""<?xml version='1.0' encoding='utf-8'?>
<Document SchemaVersion="1"><ViewProviderData Count="{sum(map(len, parts.values()))}">{shown}</ViewProviderData><Camera settings="{camera}"/></Document>""")


def thicken(model, template, given, job):
    """The saved model is true. For the drawing only, make each ply thick enough to see."""
    narrow = given.get("width") or given["diameter"]
    paper = 250 if job["paper"] == "letter" else 420
    ply = min(PLY_ON_PAPER, 14 / given["plies"]) * narrow / paper
    if template.key in ("slab-strips", "beam-strip"):      # a strip must still look flat
        ply = min(ply, .15 * min(given["strip-width"], given.get("thickness") or given["depth"]) / given["plies"])
    if ply > given["ply-thickness"]:
        model.params.set(f"B{model.names.index('PlyThickness') + 2}", f"{ply:.4f} mm")
        model.doc.recompute()


def holes_in(objects, diameter):
    return sum(isinstance(f.Surface, Part.Cylinder) and abs(2 * f.Surface.Radius - diameter) < 1e-6 for o in objects for f in o.Shape.Faces)


def healthy(objects):
    return all(o.isValid() and o.Shape.isValid() and o.Shape.Solids and o.Shape.Volume > 0 for o in objects)


def project(parts, look, cut):
    """What is seen from one side, as flat lines in millimetres. See View in sheet.py."""
    import TechDraw
    right, up = SIDES[look]
    out = right.cross(up)
    turn = App.Placement(App.Matrix(right.x, right.y, right.z, 0, up.x, up.y, up.z, 0, out.x, out.y, out.z, 0, 0, 0, 0, 1))
    shapes = {}
    for name, objects in parts.items():
        shapes[name] = []
        for solid in (s for o in objects for s in o.Shape.Solids):
            solid = solid.copy()
            solid.Placement = turn.multiply(solid.Placement)
            shapes[name].append(solid)
    seen = {"boxes": {}, "lines": [], "hidden": [], "circles": [], "cuts": {}}
    for name, group in shapes.items():
        found = [s.optimalBoundingBox() for s in group]
        seen["boxes"][name] = [Box(b.XMin, b.YMin, b.XMax, b.YMax) for b in found]
    if cut:
        wraps = sorted((s.BoundBox.Center.z for s in shapes["wrap"]))
        level = wraps[len(wraps) // 2]
        for name, group in shapes.items():
            loops = [flat(wire.OrderedEdges) for s in group for wire in s.slice(V(0, 0, 1), level)]
            seen["cuts"][name] = loops
        return seen
    groups = TechDraw.projectEx(Part.makeCompound([s for group in shapes.values() for s in group]), V(0, 0, 1))
    for name, wanted in (("lines", (groups[0], groups[3])), ("hidden", (groups[5], groups[8]) if "steel" in parts else ())):
        for edge in (e for shape in wanted for e in shape.Edges):
            seen[name].append(flat([edge]))
            if name == "lines" and isinstance(edge.Curve, Part.Circle) and edge.isClosed():
                seen["circles"].append((edge.Curve.Center.x, edge.Curve.Center.y, 2 * edge.Curve.Radius))
    return seen


def flat(edges):
    """Edges that follow each other, as one line of points."""
    runs = []
    for edge in edges:
        if isinstance(edge.Curve, Part.Line):
            runs.append([(v.X, v.Y) for v in edge.Vertexes])
        else:
            turns = edge.Length / edge.Curve.Radius if hasattr(edge.Curve, "Radius") else 3
            runs.append([(p.x, p.y) for p in edge.discretize(Number=max(8, int(turns * 24)))])
    # Each edge has its own direction. Turn them so that every one starts where the last one ended.
    if len(runs) > 1 and min(dist(runs[0][0], p) for p in (runs[1][0], runs[1][-1])) < min(dist(runs[0][-1], p) for p in (runs[1][0], runs[1][-1])):
        runs[0].reverse()
    for last, run in zip(runs, runs[1:]):
        if dist(last[-1], run[0]) > dist(last[-1], run[-1]):
            run.reverse()
    return [point for run in runs for point in run]


# ---- cad check

def look_at(doc):
    """Something that changes whenever the finished shape does, and whether all of it is sound."""
    found, sound = [], True
    for o in solids(doc):
        s = o.Shape
        found += [round(s.Volume, 4), round(s.Area, 4), sorted(tuple(round(n, 4) + 0.0 for n in v.Point) for v in s.Vertexes)]
        sound = sound and s.isValid()
    return found, sound and bool(found) and not any("Invalid" in o.State or "Error" in o.State for o in doc.Objects)


def nudged(content):
    """Other values to try for a spreadsheet cell, or none when it holds a formula or words."""
    import re
    found = re.fullmatch(r"=?\s*(-?\d*\.?\d+(?:e[-+]?\d+)?)\s*([a-zA-Zµ°]*|'|\")\s*", content)
    if not found:
        return []
    number, unit = float(found[1]), found[2]
    if not unit and number == int(number) and abs(number) < 100:
        return [f"{int(number) + 1}", f"{number * 1.05 + .01:.6g}", *([f"{int(number) - 1}"] if number > 1 else [])]
    return [f"{number * k + (0 if number else 1) * way:.10g} {unit}".strip() for k, way in ((1.05, 1), (.95, .5))]


def check(work, job):
    import re
    doc = App.openDocument(job["path"], True)
    doc.recompute()
    before, sound = look_at(doc)
    result = {"sound": sound, "solids": len(solids(doc)), "sizes": [], "dimensions": 0}
    for sheet in (o for o in doc.Objects if o.isDerivedFrom("Spreadsheet::Sheet")):
        for cell in sheet.getUsedCells():
            name, content = sheet.getAlias(cell), sheet.getContents(cell)
            if not name or not nudged(content):
                continue
            changed = works = False
            for value in nudged(content):
                sheet.set(cell, value)
                doc.recompute()
                now, fine = look_at(doc)
                changed, works = changed or now != before, works or (fine and now != before)
                if works:
                    break
            sheet.set(cell, content)
            doc.recompute()
            result["sizes"].append({"name": name, "value": re.sub("^[='+]+", "", content), "changes": changed, "sound": works or not changed and sound})
    App.closeDocument(doc.Name)
    return result


# ----

def main():
    work = os.environ["CAD_WORK"]
    with open(os.path.join(work, "request.json"), encoding="utf-8") as f:
        jobs = json.load(f)
    results = []
    for job in jobs:
        began = time.monotonic()
        try:
            result = {"make": make, "check": check}[job["do"]](work, job)
        except Exception as error:
            result = {"problem": str(error) or type(error).__name__, "trace": traceback.format_exc()}
        results.append({**result, "seconds": round(time.monotonic() - began, 2)})
    with open(os.path.join(work, "result.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False)


if os.environ.get("CAD_WORK"):
    main()
