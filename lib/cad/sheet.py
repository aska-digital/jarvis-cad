"""The drawing sheet: SVG in points (1/72 in), drawn at a true scale. Views come from the model itself."""
import re
from collections import namedtuple
from html import escape
from math import cos, hypot, radians, sin

from .sizes import write

PAPER = {"letter": (792, 612, 24, 200), "b": (1224, 792, 36, 250)}  # width, height, margin, side column
# (paper size / real size, how it is written)
SCALES = {
    "us": [(8, "8:1"), (4, "4:1"), (2, "2:1"), (1, "Full size"), (1 / 2, "6\" = 1'-0\""), (1 / 4, "3\" = 1'-0\""), (1 / 8, "1 1/2\" = 1'-0\""), (1 / 12, "1\" = 1'-0\""),
           (1 / 16, "3/4\" = 1'-0\""), (1 / 24, "1/2\" = 1'-0\""), (1 / 32, "3/8\" = 1'-0\""), (1 / 48, "1/4\" = 1'-0\""), (1 / 64, "3/16\" = 1'-0\""),
           (1 / 96, "1/8\" = 1'-0\""), (1 / 128, "3/32\" = 1'-0\""), (1 / 192, "1/16\" = 1'-0\""), (1 / 240, "1\" = 20'"), (1 / 480, "1\" = 40'"), (1 / 1200, "1\" = 100'")],
    "si": [(n, f"{n}:1") for n in (10, 5, 2)] + [(1 / n, f"1:{n}") for n in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000)],
}
POINTS = 72 / 25.4
LOOK = {"concrete": "#ececec", "wrap": "#c3d0dc", "lap": "#a9bbcb"}  # seen from outside
CUT = {"concrete": "#e2e2e2", "wrap": "#1f3a52", "lap": "#4d7ea8"}  # cut through
STYLE = """
text{font-family:'Liberation Sans','Noto Sans','Noto Sans Arabic',sans-serif;fill:#000;stroke:#fff;stroke-width:2;paint-order:stroke}
.o{fill:none;stroke:#000;stroke-width:1;stroke-linecap:round;stroke-linejoin:round}
.h{fill:none;stroke:#000;stroke-width:.6;stroke-dasharray:4 2.5}
.c{fill:none;stroke:#000;stroke-width:.4;stroke-dasharray:9 2 2 2}
.d{fill:none;stroke:#000;stroke-width:.4}
.a{fill:#000;stroke:none}
.r{fill:none;stroke:#000;stroke-width:.6}
"""


class Box(namedtuple("Box", "left bottom right top")):
    width = property(lambda b: b.right - b.left)
    height = property(lambda b: b.top - b.bottom)
    x = property(lambda b: (b.left + b.right) / 2)
    y = property(lambda b: (b.bottom + b.top) / 2)

    @staticmethod
    def around(boxes):
        return Box(min(b.left for b in boxes), min(b.bottom for b in boxes), max(b.right for b in boxes), max(b.top for b in boxes))


Dot = namedtuple("Dot", "x y d")


def width_of(text, size):
    """About how wide the text prints. A little generous."""
    return size * sum(.3 if c in " .,:;'|ilIjtf/()-\"" else .85 if c in "mwMW@" else .7 if c.isupper() else .56 for c in text)


def lines_of(text, size, room):
    """The text in lines that fit. A single word too long for a line is cut."""
    lines = [""]
    for word in re.sub(r"(\d) (\d+/\d)", "\\1\u00a0\\2", text).split(" "):    # 1 1/2 stays on one line
        if lines[-1] and width_of(f"{lines[-1]} {word}", size) > room:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return [fitted(line, size, room).replace("\u00a0", " ") for line in lines]


def fitted(text, size, room):
    if width_of(text, size) <= room:
        return text
    while text and width_of(text + "…", size) > room:
        text = text[:-1]
    return text.rstrip() + "…"


class Sheet:
    def __init__(self, project, sizes, system, paper="letter"):
        """project(look, cut) gives what is seen from one side: see worker.py."""
        self.project, self.sizes, self.system, self.paper = project, sizes, system, paper
        self.w, self.h, self.margin, self.side = PAPER[paper]
        self.block = 74
        self.room = Box(self.margin, self.h - self.margin - self.block, self.w - self.margin - self.side, self.margin)  # y grows downwards here
        self.out, self.scales, self.notes = [], [], []

    def write(self, mm, unit="in"):
        return write(mm, unit, self.system)

    def note(self, text):
        self.notes.append(text)

    # ---- Marks, in points

    def line(self, x1, y1, x2, y2, kind="d"):
        self.out.append(f'<path class="{kind}" d="M{x1:.2f} {y1:.2f}L{x2:.2f} {y2:.2f}"/>')

    def path(self, loops, kind="o", fill=None):
        d = "".join("M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in loop) + ("Z" if fill else "") for loop in loops)
        self.out.append(f'<path class="{kind}" d="{d}"' + (f' style="fill:{fill};fill-rule:evenodd"' if fill else "") + "/>")

    def text(self, x, y, text, size=8, anchor="start", bold=False, turn=False):
        extra = f' transform="rotate(-90 {x:.2f} {y:.2f})"' if turn else ""
        self.out.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" text-anchor="{anchor}"'
                        f'{" font-weight=\"bold\"" if bold else ""}{extra}>{escape(text)}</text>')

    def arrow(self, x, y, dx, dy):
        """A point at x, y, coming from the direction dx, dy (length 1)."""
        bx, by = x + dx * 6, y + dy * 6
        self.out.append(f'<path class="a" d="M{x:.2f} {y:.2f}L{bx - dy * 1.3:.2f} {by + dx * 1.3:.2f}L{bx + dy * 1.3:.2f} {by - dx * 1.3:.2f}Z"/>')

    # ---- Views

    def slot(self, x, y, w, h):
        """A share of the drawing area, as left, top, width, height in points."""
        r = self.room
        high = r.bottom - r.top
        return r.left + x * r.width, r.top + y * high, w * r.width, h * high

    def view(self, x, y, w, h, look, caption, pad, cut=False, fit=None, scale=None):
        seen = self.project(look, cut)
        view = View(self, seen, self.slot(x, y, w, h), pad, fit)
        view.place(scale or view.best(), caption)
        return view

    def pair(self, look, caption, look2, caption2, share, pad, pad2):
        """Two views side by side at the same scale."""
        views = [View(self, self.project(look, False), self.slot(0, 0, share, 1), pad),
                 View(self, self.project(look2, False), self.slot(share, 0, 1 - share, 1), pad2)]
        scale = min(v.best() for v in views)
        for view, words in zip(views, (caption, caption2)):
            view.place(scale, words)
        return views

    # ---- The page

    def finish(self, title, job, date, file, table, quantities):
        """table: (name, US, SI, assumed). quantities: (name, text)."""
        left, right, top, bottom = self.margin, self.w - self.margin, self.margin, self.h - self.margin
        line = bottom - self.block
        self.out.append(f'<rect class="r" x="{left}" y="{top}" width="{right - left}" height="{bottom - top}" style="stroke-width:1.2"/>')
        self.line(left, line, right, line, "r")
        side = right - self.side
        self.line(side, top, side, line, "r")
        self.column(side + 9, top + 15, self.side - 18, line, table, quantities)
        # Title block
        low = bottom - 17
        self.line(left, low, right, low, "r")
        cells = (("TITLE", title, .36), ("JOB", job or "", .27), ("DATE", date, .1), ("SCALE", self.scales[0] if len(set(self.scales)) == 1 else "As shown", .12), ("FILE", file, .15))
        x = left
        for i, (name, words, share) in enumerate(cells):
            room = share * (right - left) - 12
            if i:
                self.line(x, line, x, low, "r")
            self.text(x + 6, line + 11, name, 6)
            size = next((n for n in (12, 10, 9) if width_of(words, n) <= room), 9)
            rows = lines_of(words, size, room)
            rows = rows[:2] + ["…"] * (len(rows) > 2)
            for n, words in enumerate(rows):
                self.text(x + 6, line + 28 + n * (size + 1), words, size, bold=name == "TITLE")
            x += share * (right - left)
        self.text((left + right) / 2, bottom - 5.5, "Drawn from the sizes given. Not for construction until checked by the engineer of record.", 8.5, "middle", bold=True)

    def column(self, x, y, w, floor, table, quantities):
        size = 7
        self.text(x, y, "SIZES", 8, bold=True)
        for name, us, si, assumed in table:
            y += 11
            self.text(x, y, fitted(name + ("*" if assumed else ""), size, w * .54), size)
            self.text(x + w * .76, y, us, size, "end")
            self.text(x + w, y, si, size, "end")
        if any(row[3] for row in table):
            y += 11
            self.text(x, y, "* Not given. A usual value was used.", size)
        y += 20
        self.text(x, y, "QUANTITIES", 8, bold=True)
        for name, words in quantities:
            for i, row in enumerate(lines_of(f"{name}: {words}", size, w)):
                y += 9 if i else 12
                self.text(x, y, row, size)
        y += 20
        self.text(x, y, "NOTES", 8, bold=True)
        for note in self.notes:
            for i, row in enumerate(lines_of(note, size, w)):
                y += 9 if i else 12
                self.text(x, y, row, size)
        if y > floor - 4:
            raise RuntimeError("the notes do not fit on the sheet")

    def svg(self):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w / 72}in" height="{self.h / 72}in" viewBox="0 0 {self.w} {self.h}">'
                f'<style>{STYLE}</style><rect width="{self.w}" height="{self.h}" fill="#fff"/>{"".join(self.out)}</svg>')


class View:
    """One view. Positions are in real millimetres as seen from that side; distances to labels are in points."""

    def __init__(self, sheet, seen, slot, pad, fit=None):
        self.sheet, self.seen, self.slot = sheet, seen, slot
        left, top, right, bottom = pad
        self.area = (slot[0] + left, slot[1] + top, slot[2] - left - right, slot[3] - top - bottom - 24)
        self.extent = Box.around([b for boxes in seen["boxes"].values() for b in boxes])
        self.fit = self.box(fit) if fit else self.extent

    def best(self):
        """The biggest usual scale that fits."""
        return next((s for s in SCALES[self.sheet.system]
                     if self.fit.width * s[0] * POINTS <= self.area[2] and self.fit.height * s[0] * POINTS <= self.area[3]), SCALES[self.sheet.system][-1])

    def place(self, scale, caption):
        sheet, (x, y, w, h) = self.sheet, self.area
        self.k = scale[0] * POINTS
        self.cx, self.cy = x + w / 2, y + h / 2
        sheet.scales.append(scale[1])
        for part, boxes in self.seen["boxes"].items():
            for b in boxes if part in LOOK and not self.seen["cuts"] else ():
                sheet.path([[self.at(x, y) for x, y in ((b.left, b.bottom), (b.right, b.bottom), (b.right, b.top), (b.left, b.top))]], "a", LOOK[part])
        for part, loops in self.seen["cuts"].items():
            sheet.path([[self.at(*p) for p in loop] for loop in loops], "o" if part == "concrete" else "d", CUT[part])
        for kind, name in (("h", "hidden"), ("o", "lines")):
            if self.seen[name]:
                sheet.path([[self.at(*p) for p in line] for line in self.seen[name]], kind)
        floor = self.slot[1] + self.slot[3]
        sheet.text(self.cx, floor - 13, caption, 9, "middle", bold=True)
        sheet.text(self.cx, floor - 4, scale[1], 7, "middle")

    def at(self, x, y):
        return self.cx + (x - self.fit.x) * self.k, self.cy - (y - self.fit.y) * self.k

    def boxes(self, part):
        return self.seen["boxes"].get(part, [])

    def box(self, part):
        return Box.around(self.boxes(part))

    def holes(self):
        """The holes seen face on, from the lower left."""
        want = self.sheet.sizes["hole"]
        return sorted((Dot(x, y, d) for x, y, d in self.seen["circles"] if abs(d - want) < 1e-3), key=lambda h: (round(h.y, 3), h.x))

    # ---- Dimensions. The number is always the distance measured on the model.

    def across(self, a, b, side="bottom", row=1, unit="in", sign="", note="", outside="right"):
        s, words = self.sheet, " ".join(filter(None, [sign + self.sheet.write(b - a, unit), note]))
        edge = self.at(0, self.extent.bottom if side == "bottom" else self.extent.top)[1]
        way = 1 if side == "bottom" else -1
        y = edge + way * (4 + 16 * row)
        x1, x2 = self.at(a, 0)[0], self.at(b, 0)[0]
        for x in (x1, x2):
            s.line(x, edge + way * 3, x, y + way * 3)
        self.measured(x1, x2, y, words, outside, lambda p, q: (p, q))

    def up(self, a, b, side="left", row=1, unit="in", note="", inside=True):
        s, words = self.sheet, " ".join(filter(None, [self.sheet.write(b - a, unit), note]))
        edge = self.at(self.extent.left if side == "left" else self.extent.right, 0)[0]
        way = -1 if side == "left" else 1
        x = edge + way * (24 * row - 6)
        y1, y2 = self.at(0, a)[1], self.at(0, b)[1]
        for y in (y1, y2):
            s.line(edge + way * 3, y, x + way * 3, y)
        self.measured(-y1, -y2, x, words, side, lambda p, q: (q, -p), turn=True, inside=inside)

    def measured(self, p1, p2, q, words, outside, xy, turn=False, inside=True):
        """The line, arrows and number between two ticks. xy turns (along, across) into a place on the page.
        inside=False keeps the number out of the middle, where another line would cross it."""
        s, gap = self.sheet, p2 - p1
        size = next((n for n in (8, 7, 6) if inside and width_of(words, n) <= gap - 3), None)
        ux, uy = xy(1, 0)[0] - xy(0, 0)[0], xy(1, 0)[1] - xy(0, 0)[1]
        reach = 0 if gap > 15 else 9
        s.line(*xy(p1 - reach, q), *xy(p2 + reach, q))
        turned = -1 if reach else 1
        s.arrow(*xy(p1, q), ux * turned, uy * turned)
        s.arrow(*xy(p2, q), -ux * turned, -uy * turned)
        if size:
            s.text(*xy((p1 + p2) / 2, q - 2.5), words, size, "middle", turn=turn)
        elif turn and inside:
            s.text(q + (4 if outside == "right" else -4), -(p1 + p2) / 2 + 2.8, words, 8, "start" if outside == "right" else "end")
        elif outside == "left":
            s.text(*xy(p1 - reach - 3, q + (2.5 if reach else -2.5)), words, 8 if reach else 7, "end")
        else:
            s.text(*xy(p2 + reach + 3, q + (2.5 if reach else -2.5)), words, 8 if reach else 7, turn=turn)

    def chain(self, points, side):
        """Holes in a row: the first and last to the edges, the equal spaces between them as one, and the whole."""
        write, flat = self.sheet.write, side == "bottom"
        draw = self.across if flat else self.up
        first, *middle, last = [b - a for a, b in zip(points, points[1:])]

        def fits(words, gap):
            return width_of(words, 6) <= gap * self.k - 3
        draw(points[0], points[1], side, **({"outside": "left"} if flat else {}))
        draw(points[-2], points[-1], side)
        if middle:
            whole, spaces = points[-2] - points[1], f"= {len(middle)} x {write(middle[0])}" if len(middle) > 1 else ""
            if not fits(f"{write(whole)} {spaces}".strip(), whole):               # a longer one would run over its neighbors
                self.sheet.note(f"The holes are {write(middle[0])} apart {'across' if flat else 'up'}, center to center.")
                spaces = ""
            if fits(write(whole), whole):
                draw(points[1], points[-2], side, note=spaces)
        beside = [] if flat else [width_of(write(gap), 8) for gap in (first, last) if not fits(write(gap), gap)]
        draw(points[0], points[-1], side, row=max([2] + [(width + 32) / 24 for width in beside]))

    def strips(self, boxes, s, upright=False):
        """Width of the first strip, the spacing of two, and how far the first is from the edge."""
        if "strip-width" not in s:
            return
        draw, side = (self.up, "right") if upright else (self.across, "bottom")
        along = (lambda b: (b.bottom, b.top)) if upright else (lambda b: (b.left, b.right))
        count = round((along(boxes[0])[1] - along(boxes[0])[0]) / s["strip-width"])
        if count > 1:                                         # strips that touch are one solid: draw the joints
            b = boxes[0]
            if upright:
                boxes = [Box(b.left, b.top - (n + 1) * b.height / count, b.right, b.top - n * b.height / count) for n in range(count)]
            else:
                boxes = [Box(b.left + n * b.width / count, b.bottom, b.left + (n + 1) * b.width / count, b.top) for n in range(count)]
            self.sheet.path([[self.at(b.left, b.bottom), self.at(*((b.right, b.bottom) if upright else (b.left, b.top)))] for b in (boxes[:-1] if upright else boxes[1:])])
        if len(boxes) > 1:                                    # first, so that its lines pass behind the width
            middle = sorted(sum(along(b)) / 2 for b in (boxes[-2:] if upright or len(boxes) == 2 else boxes[1:3]))
            draw(*middle, side if upright else "top", row=2 if upright else 1, note="on center")
        # Of two strips, the first has a spacing line at its middle, where the width would be written.
        draw(*along(boxes[0]), side, **({"inside": False} if upright and len(boxes) == 2 else {}))
        edge = abs(along(self.box("concrete"))[upright] - along(boxes[0])[upright])
        if edge > 1e-3:
            self.sheet.note(f"The {'strips are' if len(boxes) > 1 else 'strip is'} centered, {self.sheet.write(edge)} from each {'edge' if upright else 'end'}.")

    # ---- Labels

    def leader(self, x, y, dx, dy, words):
        """An arrow to x, y on the model, from a label dx, dy points away (up is positive)."""
        s, (px, py) = self.sheet, self.at(x, y)
        ey, way = py - dy, 1 if dx >= 0 else -1
        sx, _, sw, _ = self.slot
        need = 12 + min(60, width_of(words, 8))               # the label starts closer when the words need the room
        ex = min(px + dx, sx + sw - need) if way > 0 else max(px + dx, sx + need)
        dx = ex - px
        length = (dx * dx + dy * dy) ** .5
        s.arrow(px, py, dx / length, -dy / length)
        s.line(px, py, ex, ey)
        s.line(ex, ey, ex + 6 * way, ey)
        rows = lines_of(words, 8, (sx + sw - ex if way > 0 else ex - sx) - 11.9)
        for i, row in enumerate(rows):
            s.text(ex + 9 * way, ey + 2.8 + i * 9.5 - (len(rows) - 1) * 4.75, row, 8, "start" if way > 0 else "end")

    def level(self, y, words):
        """A line across the view, such as the underside of a slab."""
        left, right, high = *(self.at(x, y)[0] for x in (self.extent.left, self.extent.right)), self.at(0, y)[1]
        self.sheet.line(left - 26, high, right + 60, high, "o")
        self.sheet.text(right + 14, high - 4, words, 8)

    def ring(self, x, y, d, words):
        """The bolt circle, with its size."""
        px, py = self.at(x, y)
        r = d / 2
        self.sheet.out.append(f'<circle class="c" cx="{px:.2f}" cy="{py:.2f}" r="{r * self.k:.2f}"/>')
        holes = self.holes()

        def clear(angle):                                     # of the holes and their center marks
            return min(hypot(x + r * cos(angle) - h.x, y + r * sin(angle) - h.y) - h.d / 2 for h in holes) * self.k
        angle = radians(min(range(90, 181), key=lambda n: (-min(8, clear(radians(n))), abs(n - 135))))
        out = (self.extent.width / 2 - r) * self.k + 14       # past the outside edge
        self.leader(x + r * cos(angle), y + r * sin(angle), out * cos(angle), out * sin(angle), f"⌀{self.sheet.write(d)} {words}")

    def opening(self, x, y, d, words):
        """The size of a round opening: inside it, or just below when it is small. An arrow from it would cross the holes."""
        (px, py), words = self.at(x, y), f"⌀{self.sheet.write(d)} {words}"
        r = d / 2 * self.k
        self.sheet.text(px, py + (2.8 if width_of(words, 8) < 1.8 * r else r + 10), words, 8, "middle")

    def hole_note(self, holes, words=""):
        for h in holes:
            r = h.d / 2 + 5 / self.k
            for a, b in (((h.x - r, h.y), (h.x + r, h.y)), ((h.x, h.y - r), (h.x, h.y + r))):
                self.sheet.line(*self.at(*a), *self.at(*b), "c")
        h = max(holes, key=lambda h: h.x + h.y)
        r = h.d / 2 * .7071
        top = self.at(0, self.extent.top)[1] - self.at(0, h.y)[1]
        way = 1 if self.slot[0] + self.slot[2] - self.at(h.x, 0)[0] > 98 else -1         # to the left when there is no room on the right
        self.leader(h.x + way * r, h.y + r, way * 26, 18 - top, f"{len(holes)} {'hole' if len(holes) == 1 else 'holes'}{words}: ⌀{self.sheet.write(h.d)}")
