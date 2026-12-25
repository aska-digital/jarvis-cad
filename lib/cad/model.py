"""Building blocks for the templates. Only works inside FreeCAD.

Everything takes its size from the "Params" spreadsheet: a template gives expressions such as
"Width/2 - Edge", and each one is bound to a named sketch constraint or a property.
"""
import re

import FreeCAD as App
import Part
import Sketcher

V = App.Vector
O = V(0, 0, 0)
START, END, CENTRE = 1, 2, 3
ORIGIN, X_AXIS, Y_AXIS = (-1, START), -1, -2


class Model:
    def __init__(self, name, rows):
        """rows: (name in the spreadsheet, value or =formula, what it is)"""
        self.doc = App.newDocument(name)
        self.params = self.doc.addObject("Spreadsheet::Sheet", "Params")
        self.names, self.rows = [], 1
        for column, text in zip("ABC", ("Change these values", "Value", "What it is")):
            self.params.set(f"{column}1", text)
        self.params.setStyle("A1:C1", "bold")
        for column, width in (("A", 170), ("B", 110), ("C", 380)):
            self.params.setColumnWidth(column, width)
        self.rowed(rows)

    def rowed(self, rows):
        for name, value, label in rows:
            self.rows += 1
            self.params.set(f"A{self.rows}", name)
            self.params.set(f"B{self.rows}", value)
            self.params.setAlias(f"B{self.rows}", name)
            self.params.set(f"C{self.rows}", label)
            self.names.append(name)
        self.doc.recompute()

    def worked_out(self, name, formula, label):
        self.rowed([(name, f"={formula}", f"{label} (worked out, do not change)")])

    def value(self, expression):
        found = self.params.evalExpression(expression)
        return float(getattr(found, "Value", found))

    def bind(self, thing, prop, expression):
        thing.setExpression(prop, re.sub(rf"\b({'|'.join(self.names)})\b", r"Params.\1", expression))

    # ---- Sketches

    def body(self, name, label=None):
        body = self.doc.addObject("PartDesign::Body", name)
        body.Label = label or name
        return body

    def origin(self, body, role):
        return next(f for f in body.Origin.OriginFeatures if f.Role == role)

    def sketch(self, body, name, plane="XY", lift=None, shift=None):
        """lift moves the sketch off its plane, shift moves it sideways."""
        sketch = body.newObject("Sketcher::SketchObject", name)
        sketch.AttachmentSupport = [(self.origin(body, f"{plane}_Plane"), "")]
        sketch.MapMode = "FlatFace"
        for axis, size in (("z", lift), ("x", shift)):
            if size:
                self.bind(sketch, f".AttachmentOffset.Base.{axis}", size)
        return sketch

    def rule(self, sketch, name, kind, *where, size):
        """A named constraint whose size follows the spreadsheet."""
        taken = {c.Name for c in sketch.Constraints}
        name = next(n for n in (name, *(f"{name}{i}" for i in range(2, 99))) if n not in taken)
        index = sketch.addConstraint(Sketcher.Constraint(kind, *where, self.value(size)))
        sketch.renameConstraint(index, name)
        self.bind(sketch, f"Constraints.{name}", size)

    def put(self, sketch, point, x=None, y=None):
        """Hold a point at x or y from the origin."""
        for axis, size in (("X", x), ("Y", y)):
            if size is None:
                continue
            now = self.value(size)
            if abs(now) < 1e-9:
                sketch.addConstraint(Sketcher.Constraint("PointOnObject", *point, Y_AXIS if axis == "X" else X_AXIS))
            elif now > 0:
                self.rule(sketch, axis, f"Distance{axis}", *ORIGIN, *point, size=size)
            else:
                self.rule(sketch, axis, f"Distance{axis}", *point, *ORIGIN, size=f"-({size})")

    def outline(self, sketch, corners):
        """A closed outline of level and upright lines. corners: (x, y) or (x, y, radius), as expressions."""
        points = [V(self.value(c[0]), self.value(c[1])) for c in corners]
        radii = [self.value(c[2]) if len(c) > 2 else 0 for c in corners]
        first, count = sketch.GeometryCount, len(corners)
        for i, point in enumerate(points):
            after = (i + 1) % count
            along = (points[after] - point).normalize()
            sketch.addGeometry(Part.LineSegment(point + along * radii[i], points[after] - along * radii[after]), False)
        for i, corner in enumerate(corners):
            line, before, after = first + i, first + (i - 1) % count, (i + 1) % count
            level = abs(points[after].y - points[i].y) < 1e-9
            sketch.addConstraint(Sketcher.Constraint("Horizontal" if level else "Vertical", line))
            self.put(sketch, (line, START), **({"y": corner[1]} if level else {"x": corner[0]}))
            if not radii[i]:
                sketch.addConstraint(Sketcher.Constraint("Coincident", before, END, line, START))
                continue
            came, leaves = (points[i] - points[i - 1]).normalize(), (points[after] - points[i]).normalize()
            centre, r = points[i] - came * radii[i] + leaves * radii[i], radii[i]
            middle = centre + (came - leaves).normalize() * r
            arc = sketch.addGeometry(Part.Arc(points[i] - came * r, middle, points[i] + leaves * r), False)
            # FreeCAD keeps arcs anticlockwise, so going round a clockwise corner the two ends swap.
            ends = (START, END) if came.cross(leaves).z > 0 else (END, START)
            sketch.addConstraint(Sketcher.Constraint("Tangent", before, END, arc, ends[0]))
            sketch.addConstraint(Sketcher.Constraint("Tangent", line, START, arc, ends[1]))
            self.rule(sketch, "Radius", "Radius", arc, size=corner[2])

    def circle(self, sketch, name, diameter, x="0 mm", y="0 mm"):
        circle = sketch.addGeometry(Part.Circle(V(self.value(x), self.value(y)), V(0, 0, 1), self.value(diameter) / 2), False)
        self.put(sketch, (circle, CENTRE), x, y)
        self.rule(sketch, name, "Diameter", circle, size=diameter)

    # ---- Solids

    def pad(self, body, sketch, length):
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        self.bind(pad, "Length", length)
        self.doc.recompute()
        return pad

    def cut(self, body, sketch, reverse=False):
        cut = body.newObject("PartDesign::Pocket", "Holes")
        cut.Profile, cut.Type, cut.Reversed = sketch, "ThroughAll", reverse
        return cut

    def in_line(self, body, feature, *rows):
        """Repeat a feature. rows: one or two of (axis, how many, spacing)."""
        lines = []
        for axis, count, spacing in rows:
            line = body.newObject("PartDesign::LinearPattern", "Row")
            line.Direction, line.Mode = (self.origin(body, f"{axis}_Axis"), [""]), "Spacing"
            self.bind(line, "Offset", spacing)
            self.bind(line, "Occurrences", count)
            lines.append(line)
        if len(lines) > 1:    # the second direction of a LinearPattern ignores its count in FreeCAD 1.1.4
            both = body.newObject("PartDesign::MultiTransform", "Rows")
            both.Originals, both.Transformations = [feature], lines
            body.Tip = both
        else:
            lines[0].Originals = [feature]
            body.Tip = lines[0]

    def in_circle(self, body, feature, count):
        pattern = body.newObject("PartDesign::PolarPattern", "Pattern")
        pattern.Originals, pattern.Axis, pattern.Angle = [feature], (self.origin(body, "Z_Axis"), [""]), 360
        self.bind(pattern, "Occurrences", count)
        body.Tip = pattern

    def fillet(self, body, feature, radius, chosen):
        """Round the edges for which chosen(edge) is true."""
        fillet = body.newObject("PartDesign::Fillet", "Fillet")
        fillet.Base = (feature, [f"Edge{i}" for i, edge in enumerate(feature.Shape.Edges, 1) if chosen(edge)])
        self.bind(fillet, "Radius", radius)

    def primitive(self, kind, name, **sizes):
        thing = self.doc.addObject(f"Part::{kind}", name)
        for prop, size in sizes.items():
            self.bind(thing, prop.replace("_", "."), size)
        return thing

    def common(self, name, label, a, b):
        both = self.doc.addObject("Part::MultiCommon", name)
        both.Label, both.Shapes = label, [a, b]
        return both


def solids(doc):
    """The finished things in a document: solid, and not swallowed by another solid."""
    def is_solid(o):
        return hasattr(o, "Shape") and not o.isDerivedFrom("App::Link") and bool(o.Shape.Solids)

    def used(o):
        return any(is_solid(u) or u.isDerivedFrom("PartDesign::Body") for u in o.InList if not u.isDerivedFrom("App::Part"))

    return [o for o in doc.Objects if is_solid(o) and not used(o)]
