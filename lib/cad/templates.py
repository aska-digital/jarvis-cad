"""The details cad can make. Each has its sizes, its checks, its FreeCAD model, its views and its quantities.

Nothing here needs FreeCAD until `build` is called, so sizes can be read and checked without it.
Lengths are in millimetres. "Plain" numbers are read in each size's own unit, in or ft.
"""
from dataclasses import dataclass
from math import cos, pi, sin

from .sizes import area, cut_length, write

STEEL = 490 / 304.8 ** 3  # lb per mm³, at 490 lb per cubic foot


@dataclass
class Size:
    key: str                    # as typed: strip-width
    label: str                  # as printed: Strip width
    unit: str                   # what a plain number means: in, ft, or count
    default: str = None         # a usual value, always reported as assumed
    follows: str = None         # where it comes from when not given; Template.follow works it out
    also: tuple = ()            # other names people use
    optional: bool = False      # leave it out, and the model has no such thing
    help: str = ""

    @property
    def name(self):             # in the spreadsheet: StripWidth
        return self.key.title().replace("-", "")

    @property
    def needed(self):
        return not (self.default or self.follows or self.optional)


PLIES = Size("plies", "Plies", "count", also=("ply", "layers"), help="from the design; never chosen here")
CORNER = Size("corner", "Corner radius", "in", "1/2in", also=("radius", "r"), help="how much the concrete corners are rounded")
PLY = Size("ply-thickness", "Thickness of one ply", "in", "0.04in", also=("tf",), help="for the model only; use the product data sheet")


def problem(*rules):
    """The first rule that is broken, as a sentence."""
    return next((text for broken, text in rules if broken), None)


def plied(s):
    return f"{s['plies']} {'ply' if s['plies'] == 1 else 'plies'}"


class Template:
    key = title = summary = example = ""
    sizes, notes = (), ()

    def follow(self, s):
        """Fill in the sizes that follow from the others, and drop the ones that mean nothing here."""

    def check(self, s):
        """What is wrong with these sizes, in one sentence, or None."""

    def heading(self, s, system):
        return self.title


# ---- FRP on concrete

class Frp(Template):
    material = "frp"
    notes = ("Fabric type, fiber direction, surface preparation and anchorage are not shown. Follow the design.",)

    def wrapped(self, m):
        m.worked_out("Wrap", "Plies * PlyThickness", "Thickness of the whole wrap")

    def quantities(self, s, model, system):
        """model: volume of the wrap itself in the FreeCAD model. The way round is taken to the square corners, as estimators do."""
        plies, wrap = s["plies"], s["plies"] * s["ply-thickness"]
        around, turns, rounded = self.around(s)
        length = self.covered(s)
        surface = around * length
        # The model has rounded corners and a real thickness. Take both out and it must give the same area.
        modelled = model["wrap"] / wrap - turns * wrap / 2 * length + (2 * turns / pi * 2 - turns) * rounded * length
        if abs(modelled - surface) > 0.002 * surface:
            raise RuntimeError(f"the model has {modelled:.0f} mm² of wrap, but its sizes give {surface:.0f} mm²")
        fabric = (around + s.get("lap", 0)) * length * plies
        lines = [("Fabric", f"{area(fabric)}, {plied(s)}, before waste"),
                 ("Concrete to prepare", area(surface))]
        if rounded:
            corners = round(turns * 2 / pi)
            lines.append(("Corners to round", f"{corners * length / 304.8:,.1f} ft ({corners * length / 1000:,.1f} m)"))
        return lines + self.pieces(s, around, system)

    def pieces(self, s, around, system):
        n = self.count(s)
        if n == 1 and "strip-spacing" not in s:
            return []
        lines = [("Strips", f"{n}, each {write(s['strip-width'], 'in', system)} wide and {cut_length(self.piece(s), system)} long, per ply")]
        by_coverage = self.by_coverage(s)
        if abs(by_coverage / (n * s["strip-width"] * self.piece(s)) - 1) > 0.002:
            lines.append(("Quote Builder", f"counts {area(by_coverage * s['plies'])}: it uses strip width over spacing, not whole strips"))
        return lines

    @staticmethod
    def strips_in(room, s):
        return int((room - s["strip-width"]) / s["strip-spacing"] + 1e-6) + 1 if s.get("strip-spacing") else 1

    def many(self, s):
        return self.count(s) > 300, f"That makes {self.count(s)} strips. Please check the spacing."


STRIP_RULES = (lambda s: s.get("strip-spacing") and s["strip-spacing"] < s["strip-width"],
               "The strip spacing is from center to center, so it cannot be less than the strip width.")
COUNT = "floor(({0} - StripWidth) / StripSpacing + 0.000001) + 1"


class ColumnWrap(Frp):
    key, title = "column-wrap", "Column wrap"
    summary = "FRP wrapped all the way around a rectangular or round column"
    example = 'width=11.5in depth=11.5in height=24ft plies=2'
    sizes = (
        Size("width", "Column width", "in", also=("w", "b"), optional=True, help="for a rectangular column"),
        Size("depth", "Column depth", "in", optional=True, help="for a rectangular column"),
        Size("diameter", "Column diameter", "in", optional=True, help="for a round column, instead of width and depth"),
        Size("height", "Height of the wrap", "ft", also=("h", "length", "wrap-height"), help="how much of the column is wrapped"),
        PLIES,
        Size("lap", "Lap", "in", "8in", also=("overlap",), help="how far each ply passes its own start; use the product data sheet"),
        CORNER, PLY,
        Size("start", "Wrap starts above bottom", "ft", "0in", also=("from",)),
        Size("column", "Height of the column", "ft", follows="the top of the wrap", also=("column-height",)),
    )

    def follow(self, s):
        if "diameter" in s:
            s.pop("corner", None)
        s.setdefault("column", s["start"] + s["height"])

    def check(self, s):
        round_, square = "diameter" in s, {"width", "depth"} & set(s)
        if round_ and square:
            return "Give width and depth for a rectangular column, or diameter for a round one, not both."
        if not round_ and len(square) < 2:
            return "How big is the column? Give width and depth, or diameter for a round column."
        around = self.around(s)[0]
        return problem(
            (not round_ and 2 * s["corner"] >= min(s["width"], s["depth"]), "The corner radius is too big for this column."),
            (not round_ and s["corner"] <= 0, "A rectangular column needs rounded corners before it is wrapped. Give corner=, such as 1/2in."),
            (s["lap"] <= 0, "A wrap needs a lap. Give lap=, from the product data sheet."),
            (s["lap"] > around / 2, "The lap is more than half way around the column."),
            (s["start"] + s["height"] > s["column"] + 1e-6, "The wrap goes past the top of the column. Check height, start and column."))

    def heading(self, s, system):
        if "diameter" in s:
            return f"Column wrap, {write(s['diameter'], 'in', system)} round"
        return f"Column wrap, {write(s['width'], 'in', system)} x {write(s['depth'], 'in', system)}"

    def around(self, s):
        """The way round, how far it turns (rad), and the corner radius that shortens it."""
        return (pi * s["diameter"], 2 * pi, 0) if "diameter" in s else (2 * (s["width"] + s["depth"]), 2 * pi, s["corner"])

    def covered(self, s):
        return s["height"]

    def count(self, s):
        return 1

    def pieces(self, s, around, system):
        return [("Each ply", f"{cut_length(around + s['lap'], system)} long, including the lap of {write(s['lap'], 'in', system)}")]

    def build(self, m, s):
        self.wrapped(m)

        def section(sketch, grow):
            if "diameter" in s:
                return m.circle(sketch, "Diameter", f"Diameter + 2 * ({grow})")
            x, y, r = f"(Width/2 + {grow})", f"(Depth/2 + {grow})", f"Corner + {grow}"
            m.outline(sketch, [(f"-{x}", f"-{y}", r), (x, f"-{y}", r), (x, y, r), (f"-{x}", y, r)])

        def ring(name, label, inner, outer):
            body = m.body(name, label)
            sketch = m.sketch(body, f"{name}Sketch", lift="Start")
            section(sketch, outer)
            section(sketch, inner)
            m.pad(body, sketch, "Height")
            return body

        column = m.body("Concrete")
        sketch = m.sketch(column, "ColumnSketch")
        section(sketch, "0 mm")
        m.pad(column, sketch, "Column")
        wrap = ring("FRPWrap", "FRP wrap", "0 mm", "Wrap")
        # The lap is one more ply over part of the way round, starting from the middle of the front face.
        whole = ring("LapAllRound", "One ply all round", "Wrap", "Wrap + PlyThickness")
        if "diameter" in s:
            zone = m.primitive("Cylinder", "LapZone", Radius="Diameter", Height="Height", Placement_Base_z="Start",
                               Angle="Lap / (Diameter/2 + Wrap) * 180 deg / pi")
        else:
            m.worked_out("LapTurn", "Corner + Wrap", "Radius the lap turns on")
            m.worked_out("LapPast", "max(0 mm; Lap/2 - (Width/2 - Corner))", "Half the lap, past the flat part of the face")
            quarter = "LapTurn * pi / 2"
            half = (f"(LapPast < {quarter} ? (LapPast > 0 mm ? Width/2 - Corner + LapTurn * sin(LapPast / LapTurn * 1 rad) : Lap/2) : Width)")
            zone = m.primitive("Box", "LapZone", Length=f"2 * {half}", Height="Height", Placement_Base_z="Start",
                               Width=f"PlyThickness + LapTurn + max(0 mm; LapPast - {quarter})",
                               Placement_Base_x=f"-{half}", Placement_Base_y="-(Depth/2 + Wrap + PlyThickness)")
        return {"concrete": [column], "wrap": [wrap], "lap": [m.common("Lap", "Lap", whole, zone)]}

    def draw(self, sheet, s):
        tall = sheet.view(0, 0, .32, 1, "front", "ELEVATION", pad=(62, 14, 62, 10))
        concrete, wrap, lap = (tall.box(p) for p in ("concrete", "wrap", "lap"))
        tall.up(wrap.bottom, wrap.top, "left", unit="ft")
        if concrete.height > wrap.height * 1.001:
            tall.up(concrete.bottom, concrete.top, "left", row=2, unit="ft")
            if wrap.bottom > concrete.bottom + 1e-3:
                tall.up(concrete.bottom, wrap.bottom, "right", unit="ft")
        cut = sheet.view(.32, 0, .68, 1, "top", "SECTION", pad=(50, 60, 90, 40), cut=True, fit="concrete")
        c, w = cut.box("concrete"), cut.box("wrap")
        cut.across(c.left, c.right, "bottom")
        if "diameter" not in s:
            cut.up(c.bottom, c.top, "left")
            r = s["corner"]
            cut.leader(c.right - r * .293, c.top - r * .293, 34, 30, f"Round corners to {sheet.write(r)} radius")
        fabric, lap = f"{plied(s)} of FRP fabric", f"{sheet.write(s['lap'])} lap, each ply"
        if "diameter" in s:
            r, middle = w.width / 2, s["lap"] / s["diameter"]
            cut.leader(c.x + r * cos(middle), c.y + r * sin(middle), 24, 30, lap)
            cut.leader(c.x + r * cos(.6), c.y - r * sin(.6), 24, -24, fabric)
        else:
            cut.leader(w.right, c.y, 30, 0, fabric)
            cut.leader(c.x + min(s["lap"], c.width) * .3, cut.box("lap").bottom, 30, -44, lap)
        sheet.note("Stagger the laps from ply to ply and band to band, unless the design says otherwise.")


class BeamUWrap(Frp):
    key, title = "beam-u-wrap", "Beam U-wrap"
    summary = "FRP on both sides and the bottom of a beam, continuous or in strips"
    example = 'width=12in depth=24in length=20ft plies=1 strip-width=12in strip-spacing=18in'
    sizes = (
        Size("width", "Beam width", "in", also=("w", "b")),
        Size("depth", "Beam depth below the slab", "in", also=("d", "h", "height")),
        Size("length", "Length wrapped", "ft", also=("l",)),
        PLIES,
        Size("strip-width", "Strip width", "in", optional=True, help="leave out for a continuous wrap"),
        Size("strip-spacing", "Strip spacing, on center", "in", optional=True, also=("spacing",), help="leave out for a continuous wrap"),
        CORNER, PLY,
    )

    def check(self, s):
        return problem(
            (("strip-width" in s) != ("strip-spacing" in s), "For strips, give both strip-width and strip-spacing. For a continuous wrap, leave both out."),
            (STRIP_RULES[0](s), STRIP_RULES[1]),
            (s.get("strip-width", 0) > s["length"], "The strips are wider than the length to be wrapped."),
            (s["corner"] <= 0, "A beam needs rounded bottom corners before it is wrapped. Give corner=, such as 1/2in."),
            (2 * s["corner"] >= s["width"] or s["corner"] >= s["depth"], "The corner radius is too big for this beam."),
            self.many(s))

    def heading(self, s, system):
        return f"Beam U-wrap, {write(s['width'], 'in', system)} x {write(s['depth'], 'in', system)}"

    def around(self, s):
        return s["width"] + 2 * s["depth"], pi, s["corner"]

    def count(self, s):
        return self.strips_in(s["length"], s)

    def covered(self, s):
        return self.count(s) * s.get("strip-width", s["length"])

    def piece(self, s):
        return self.around(s)[0]

    def by_coverage(self, s):
        return self.piece(s) * s["length"] * min(1, s["strip-width"] / s["strip-spacing"])

    def build(self, m, s):
        self.wrapped(m)
        strips = "strip-width" in s
        beam = m.body("Concrete")
        sketch = m.sketch(beam, "BeamSketch", "YZ")
        m.outline(sketch, [("-Width/2", "-Depth", "Corner"), ("Width/2", "-Depth", "Corner"), ("Width/2", "0 mm"), ("-Width/2", "0 mm")])
        m.pad(beam, sketch, "Length")
        wrap = m.body("FRPWrap", "FRP U-wrap")
        if strips:
            m.worked_out("Strips", COUNT.format("Length"), "How many strips fit")
        sketch = m.sketch(wrap, "WrapSketch", "YZ", "(Length - StripWidth - (Strips - 1) * StripSpacing) / 2" if strips else None)
        out, low = "(Width/2 + Wrap)", "-(Depth + Wrap)"
        m.outline(sketch, [(f"-{out}", low, "Corner + Wrap"), (out, low, "Corner + Wrap"), (out, "0 mm"), ("Width/2", "0 mm"),
                           ("Width/2", "-Depth", "Corner"), ("-Width/2", "-Depth", "Corner"), ("-Width/2", "0 mm"), (f"-{out}", "0 mm")])
        pad = m.pad(wrap, sketch, "StripWidth" if strips else "Length")
        if strips:
            m.in_line(wrap, pad, ("X", "Strips", "StripSpacing"))
        return {"concrete": [beam], "wrap": [wrap]}

    def draw(self, sheet, s):
        cut = sheet.view(0, 0, 1, .66, "right", "SECTION", pad=(64, 30, 150, 34), cut=True, fit="concrete")
        c, w = cut.box("concrete"), cut.box("wrap")
        cut.across(c.left, c.right, "bottom")
        cut.up(c.bottom, c.top, "left")
        cut.level(c.top, "Underside of slab")
        r = s["corner"]
        cut.leader(c.right - r * .293, c.bottom + r * .293, 40, -14, f"Round bottom corners to {sheet.write(r)} radius")
        cut.leader(w.right, w.bottom + w.height * .62, 30, 0, f"{plied(s)} of FRP fabric, both sides and bottom")
        side = sheet.view(0, .66, 1, .34, "front", "ELEVATION", pad=(30, 30, 30, 34))
        c = side.box("concrete")
        side.across(c.left, c.right, "bottom", row=2 if "strip-width" in s else 1, unit="ft")
        side.strips(sorted(side.boxes("wrap"), key=lambda b: b.left), s)


class SoffitStrips(Frp):
    """Flat strips under a slab or a beam. They run along X and are spaced along Y."""

    def follow(self, s):
        s.setdefault("strip-length", s["length"])

    def around(self, s):
        return self.count(s) * s["strip-width"], 0, 0

    def covered(self, s):
        return s["strip-length"]

    def piece(self, s):
        return s["strip-length"]

    def count(self, s):
        return self.strips_in(s["width"], s)

    def by_coverage(self, s):
        return s["width"] * s["strip-length"] * min(1, s["strip-width"] / s["strip-spacing"])

    def check(self, s):
        return problem(
            (STRIP_RULES[0](s), STRIP_RULES[1]),
            (s["strip-width"] > s["width"], "The strip is wider than the concrete it goes on."),
            (s["strip-length"] > s["length"] + 1e-6, "The strip is longer than the concrete it goes on."),
            self.many(s))

    def build(self, m, s):
        self.wrapped(m)
        many = "strip-spacing" in s
        slab = m.body("Concrete")
        sketch = m.sketch(slab, "ConcreteSketch", "YZ")
        deep = self.deep
        m.outline(sketch, [("-Width/2", "0 mm"), ("Width/2", "0 mm"), ("Width/2", deep), ("-Width/2", deep)])
        m.pad(slab, sketch, "Length")
        wrap = m.body("FRPStrips", "FRP strips" if many else "FRP strip")
        if many:
            m.worked_out("Strips", COUNT.format("Width"), "How many strips fit")
        first = "-(StripWidth + (Strips - 1) * StripSpacing) / 2" if many else "-StripWidth / 2"
        sketch = m.sketch(wrap, "StripSketch", "YZ", lift="(Length - StripLength) / 2", shift=first)
        m.outline(sketch, [("0 mm", "-Wrap"), ("StripWidth", "-Wrap"), ("StripWidth", "0 mm"), ("0 mm", "0 mm")])
        pad = m.pad(wrap, sketch, "StripLength")
        if many:
            m.in_line(wrap, pad, ("Y", "Strips", "StripSpacing"))
        return {"concrete": [slab], "wrap": [wrap]}

    def draw(self, sheet, s):
        many = "strip-spacing" in s
        plan = sheet.view(0, 0, 1, .64, "bottom", "BOTTOM, LOOKING UP", pad=(56, 20, 100, 40))
        c = plan.box("concrete")
        strips = sorted(plan.boxes("wrap"), key=lambda b: -b.top)
        short = strips[0].width < c.width * .999
        plan.across(c.left, c.right, "bottom", unit="ft", row=2 if short else 1)
        if short:
            plan.across(strips[0].left, strips[0].right, "bottom", unit="ft")
        plan.up(c.bottom, c.top, "left", unit=self.sizes[0].unit)
        plan.strips(strips, s, upright=True)
        cut = sheet.view(0, .64, 1, .36, "right", "SECTION ACROSS", pad=(56, 24, 100, 40), cut=True, fit="concrete")
        c, first = cut.box("concrete"), cut.boxes("wrap")[-1]
        cut.up(c.bottom, c.top, "left")
        cut.leader(first.right, first.bottom, 26, -20, f"FRP {'strips' if many else 'strip'}, {plied(s)}")


class SlabStrips(SoffitStrips):
    key, title, deep = "slab-strips", "Slab strips", "Thickness"
    summary = "FRP strips under a slab, at a regular spacing"
    example = 'width=12ft length=20ft thickness=8in strip-width=12in strip-spacing=24in plies=1'
    sizes = (
        Size("width", "Slab width, across the strips", "ft", also=("w",)),
        Size("length", "Slab length, along the strips", "ft", also=("l",)),
        Size("thickness", "Slab thickness", "in", also=("t",)),
        Size("strip-width", "Strip width", "in"),
        Size("strip-spacing", "Strip spacing, on center", "in", also=("spacing",)),
        PLIES,
        Size("strip-length", "Strip length", "ft", follows="the whole length"),
        PLY,
    )

    def heading(self, s, system):
        return f"Slab strips, {write(s['strip-width'], 'in', system)} at {write(s['strip-spacing'], 'in', system)}"


class BeamStrip(SoffitStrips):
    key, title, deep = "beam-strip", "Beam bottom strip", "Depth"
    summary = "One FRP strip along the bottom of a beam"
    example = 'width=12in depth=24in length=20ft strip-width=10in strip-length=18ft plies=2'
    sizes = (
        Size("width", "Beam width", "in", also=("w", "b")),
        Size("depth", "Beam depth", "in", also=("d", "h", "height")),
        Size("length", "Beam length", "ft", also=("l",)),
        Size("strip-width", "Strip width", "in"),
        PLIES,
        Size("strip-length", "Strip length", "ft", follows="the whole length"),
        PLY,
    )

    def heading(self, s, system):
        return f"Beam bottom strip, {write(s['strip-width'], 'in', system)} wide"

    def pieces(self, s, around, system):
        return [("Each ply", f"{write(s['strip-width'], 'in', system)} wide, {write(s['strip-length'], 'ft', system)} long")]


# ---- Steel parts

class Steel(Template):
    material = "steel"
    notes = ("Material, finish, welds and bolts are not shown.",)

    def quantities(self, s, model, system):
        pounds = model["steel"] * STEEL
        return [("Weight", f"{pounds:,.1f} lb ({pounds * 0.45359237:,.1f} kg) in steel, at 490 lb/ft³"),
                ("Holes", f"{self.count(s)}, {write(s['hole'], 'in', system)} across")]


def in_edges(room, edge, count, hole):
    return hole / 2 < edge < room - hole / 2


def apart(room, edge, count, hole):
    return count == 1 or (room - 2 * edge) / (count - 1) > hole


def spacing(room, edge, count):
    """Holes spread evenly between two edge distances. A second one next to a hole in the middle goes beside it."""
    return f"({count} > 1 ? ({room} > 2*{edge} ? ({room} - 2*{edge}) / ({count} - 1) : 2*Hole) : {room})"


HOLE = Size("hole", "Hole diameter", "in", also=("hole-diameter", "hole-dia", "bolt-hole"), help="the hole, not the bolt")
THICK = Size("thickness", "Thickness", "in", also=("t",))


class Plate(Steel):
    key, title = "plate", "Plate"
    summary = "Flat plate with rows of holes"
    example = 'width=12in height=12in thickness=3/4in hole=13/16in edge=1.5in'
    sizes = (
        Size("width", "Width", "in", also=("w",)),
        Size("height", "Height", "in", also=("h", "depth", "length")),
        THICK, HOLE,
        Size("edge", "Hole center to sides", "in", also=("edge-distance",), help="for one hole across, the middle if not given"),
        Size("edge-up", "Hole center to top, bottom", "in", follows="the same as edge"),
        Size("across", "Holes across", "count", "2", also=("columns", "holes-across")),
        Size("up", "Holes up", "count", "2", also=("rows", "holes-up")),
    )

    def follow(self, s):
        if s["across"] == 1:
            s.setdefault("edge", s["width"] / 2)
        if s["up"] == 1:
            s.setdefault("edge-up", s["height"] / 2)
        elif s["across"] > 1:
            s.setdefault("edge-up", s["edge"])

    def check(self, s):
        rows = (s["width"], s["edge"], s["across"], s["hole"]), (s["height"], s["edge-up"], s["up"], s["hole"])
        return problem((not all(in_edges(*row) for row in rows), "The holes run into the edge of the plate."),
                       (not all(apart(*row) for row in rows), "The holes run into each other."))

    def heading(self, s, system):
        return f"Plate, {' x '.join(write(s[k], 'in', system) for k in ('width', 'height', 'thickness'))}"

    def count(self, s):
        return s["across"] * s["up"]

    def build(self, m, s):
        body = m.body("Plate")
        sketch = m.sketch(body, "PlateSketch")
        m.outline(sketch, [("0 mm", "0 mm"), ("Width", "0 mm"), ("Width", "Height"), ("0 mm", "Height")])
        m.pad(body, sketch, "Thickness")
        holes = m.sketch(body, "HoleSketch")
        m.circle(holes, "Hole", "Hole", "Edge", "EdgeUp")
        m.in_line(body, m.cut(body, holes, reverse=True), ("X", "Across", spacing("Width", "Edge", "Across")), ("Y", "Up", spacing("Height", "EdgeUp", "Up")))
        return {"steel": [body]}

    def draw(self, sheet, s):
        face, side = sheet.pair("top", "FRONT", "side", "SIDE", .74, pad=(70, 30, 30, 62), pad2=(20, 30, 40, 62))
        b, holes = face.box("steel"), face.holes()
        xs, ys = (sorted({round(place, 5) for place in places}) for places in ((h.x for h in holes), (h.y for h in holes)))
        face.chain([b.left, *xs, b.right], "bottom")
        face.across(b.left, b.right, "bottom", row=2)
        face.chain([b.bottom, *ys, b.top], "left")
        face.up(b.bottom, b.top, "left", row=2)
        face.hole_note(holes)
        e = side.box("steel")
        side.across(e.left, e.right, "bottom")


class Flange(Steel):
    key, title = "flange", "Flange"
    summary = "Round plate with holes on a bolt circle"
    example = 'diameter=9in thickness=15/16in bolt-circle=7.5in holes=8 hole=3/4in bore=4.5in'
    sizes = (
        Size("diameter", "Diameter", "in", also=("od",)),
        THICK,
        Size("bolt-circle", "Bolt circle", "in", also=("bc", "bcd", "pcd")),
        Size("holes", "Holes", "count", also=("bolts", "count")),
        HOLE,
        Size("bore", "Bore", "in", optional=True, also=("id",), help="the opening in the middle"),
        Size("fillet", "Rounded top edge, radius", "in", optional=True),
    )

    def check(self, s):
        bc, hole = s["bolt-circle"], s["hole"]
        return problem(
            (bc + hole >= s["diameter"] - 2 * s.get("fillet", 0), "The holes run into the outside edge. Check diameter, bolt-circle and hole."),
            (s.get("bore", 0) >= bc - hole, "The bore runs into the holes. Check bore, bolt-circle and hole."),
            (s["holes"] > 1 and bc * sin(pi / s["holes"]) <= hole, "The holes run into each other."),
            (s.get("fillet", 0) >= s["thickness"], "The rounded edge is bigger than the thickness."))

    def heading(self, s, system):
        return f"Flange, {write(s['diameter'], 'in', system)} round"

    def count(self, s):
        return s["holes"]

    def build(self, m, s):
        body = m.body("Flange")
        sketch = m.sketch(body, "DiscSketch")
        m.circle(sketch, "Diameter", "Diameter")
        if "bore" in s:
            m.circle(sketch, "Bore", "Bore")
        pad = m.pad(body, sketch, "Thickness")
        if "fillet" in s:
            m.fillet(body, pad, "Fillet", lambda e: e.BoundBox.ZMin > 1e-6 and abs(e.Curve.Radius - s["diameter"] / 2) < 1e-6)
        holes = m.sketch(body, "HoleSketch")
        m.circle(holes, "Hole", "Hole", "BoltCircle / 2")
        m.in_circle(body, m.cut(body, holes, reverse=True), "Holes")
        return {"steel": [body]}

    def draw(self, sheet, s):
        face, side = sheet.pair("top", "FRONT", "side", "SIDE", .74, pad=(30, 30, 30, 56), pad2=(20, 30, 40, 56))
        b = face.box("steel")
        holes = [h for h in face.holes() if abs(h.x - b.x) + abs(h.y - b.y) > s["hole"]]          # not the bore
        face.across(b.left, b.right, "bottom", sign="⌀")
        face.ring(b.x, b.y, 2 * max(((h.x - b.x) ** 2 + (h.y - b.y) ** 2) ** .5 for h in holes), "bolt circle")
        face.hole_note(holes, ", evenly spaced")
        if "bore" in s:
            r = s["bore"] / 2
            face.leader(b.x + r * .7071, b.y - r * .7071, *((-12, 14) if 2 * r * face.k > 110 else (18, -18)), f"⌀{sheet.write(s['bore'])} bore")
        e = side.box("steel")
        side.across(e.left, e.right, "bottom")
        if "fillet" in s:
            side.leader(e.left + s["fillet"] * .293, e.top - s["fillet"] * .293, -8, 20, f"{sheet.write(s['fillet'])} radius")


class AngleBracket(Steel):
    key, title = "angle-bracket", "Angle bracket"
    summary = "L-shaped bracket with a row of holes in each leg"
    example = 'leg=4in thickness=3/8in length=8in hole=13/16in gage=2.5in end=1.5in'
    notes = Steel.notes + ("Drawn with a square inside corner.",)
    sizes = (
        Size("leg", "Leg", "in", also=("leg1", "leg-1", "width")),
        THICK,
        Size("length", "Length", "in", also=("l",)),
        HOLE,
        Size("gage", "Hole center to back of angle", "in", also=("gauge", "g")),
        Size("end", "Hole center to the end", "in", also=("end-distance", "edge"), help="for one hole, the middle if not given"),
        Size("holes", "Holes in each leg", "count", "2"),
        Size("other-leg", "Other leg", "in", follows="the same as leg", also=("leg2", "leg-2", "height")),
    )

    def follow(self, s):
        s.setdefault("other-leg", s["leg"])
        if s["holes"] == 1:
            s.setdefault("end", s["length"] / 2)

    def check(self, s):
        row = s["length"], s["end"], s["holes"], s["hole"]
        r, short = s["hole"] / 2, min(s["leg"], s["other-leg"])
        return problem(
            (s["thickness"] >= short, "The thickness is more than the leg."),
            (s["gage"] - r <= s["thickness"], "The holes run into the other leg. Check gage."),
            (s["gage"] + r >= short, "The holes run into the edge of the leg. Check gage."),
            (not in_edges(*row), "The holes run into the end of the bracket."),
            (not apart(*row), "The holes run into each other."))

    def heading(self, s, system):
        return f"Angle bracket, {' x '.join(write(s[k], 'in', system) for k in ('leg', 'other-leg', 'thickness'))}"

    def count(self, s):
        return 2 * s["holes"]

    def build(self, m, s):
        body = m.body("Bracket")
        sketch = m.sketch(body, "AngleSketch", "YZ")
        m.outline(sketch, [("0 mm", "0 mm"), ("Leg", "0 mm"), ("Leg", "Thickness"), ("Thickness", "Thickness"), ("Thickness", "OtherLeg"), ("0 mm", "OtherLeg")])
        m.pad(body, sketch, "Length")
        for plane, reverse in (("XY", True), ("XZ", False)):
            holes = m.sketch(body, f"Hole{plane}Sketch", plane)
            m.circle(holes, "Hole", "Hole", "End", "Gage")
            m.in_line(body, m.cut(body, holes, reverse), ("X", "Holes", spacing("Length", "End", "Holes")))
        return {"steel": [body]}

    def draw(self, sheet, s):
        face, end = sheet.pair("front", "FRONT", "right", "END", .62, pad=(56, 30, 24, 62), pad2=(20, 30, 60, 62))
        b, holes = face.box("steel"), face.holes()
        face.chain([b.left, *sorted(h.x for h in holes), b.right], "bottom")
        face.across(b.left, b.right, "bottom", row=2)
        face.up(b.bottom, holes[0].y, "left")
        face.hole_note(holes, " in each leg")
        e = end.box("steel")
        end.across(e.left, e.right, "bottom")
        end.up(e.bottom, e.top, "right")
        end.across(e.left, e.left + s["thickness"], "top")
        sheet.note("The holes are in the same place in both legs.")


TEMPLATES = {t.key: t for t in (ColumnWrap(), BeamUWrap(), SlabStrips(), BeamStrip(), Plate(), Flange(), AngleBracket())}
