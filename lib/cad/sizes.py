"""Sizes as people write them: 11.5in, 24ft, 12'-6 1/2", 3/8in, 80mm. Everything inside is in millimetres."""
import re
import unicodedata
from fractions import Fraction

INCH, FOOT = Fraction(254, 10), Fraction(3048, 10)
UNITS = {**dict.fromkeys(("in", "inch", "inches", '"'), INCH), **dict.fromkeys(("ft", "foot", "feet", "'"), FOOT),
         **dict.fromkeys(("mm", "millimeter", "millimeters", "millimetre", "millimetres"), Fraction(1)), "cm": Fraction(10),
         **dict.fromkeys(("m", "meter", "meters", "metre", "metres"), Fraction(1000))}
NUMBER = r"((?:\d+(?:\s+|\s*-\s*))?\d+/\d+|\d+(?:\.\d*)?|\.\d+)"
ONE = re.compile(NUMBER + r"\s*([a-z]+|['\"])?\.?")
FEET_AND_INCHES = re.compile(NUMBER + r"\s*(?:ft\.?|foot|feet|')\s*-?\s*" + NUMBER + r"\s*(?:in\.?|inch|inches|\")?")
LONGEST = 1000 * FOOT


def plain(text):
    """The same text with ordinary digits, quote marks and fractions."""
    text = re.sub(r"(?<=\d)(?=[¼½¾⅐-⅞])", " ", text)
    text = unicodedata.normalize("NFKC", text).lower().replace("\u2044", "/")
    text = re.sub(r"[‘’′ʹ´`]", "'", re.sub(r"[“”″ʺ]|''|’’|′′", '"', text))
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", re.sub(r"[‐-―−]", "-", text)).strip()


def number(text):
    return sum(Fraction(part) for part in re.split(r"[\s-]+", text))


def read(text, unit):
    """(millimetres, "us" or "si"). A plain number is in `unit`, "in" or "ft". ValueError says what is wrong."""
    given = plain(text)
    try:
        if found := FEET_AND_INCHES.fullmatch(given):
            size, metric = number(found[1]) * FOOT + number(found[2]) * INCH, False
        elif (found := ONE.fullmatch(given)) and (found[2] or unit) in UNITS:
            size, metric = number(found[1]) * UNITS[found[2] or unit], (found[2] or unit)[0] in "mc"
        else:
            raise ValueError(f"I do not understand the size “{text}”. Write it like 11.5in, 3/8in, 24ft, 12ft6in or 300mm.")
    except ZeroDivisionError:
        raise ValueError(f"“{text}” divides by zero.") from None
    if size > LONGEST:
        raise ValueError(f"“{text}” is longer than 1,000 ft. Is the unit right?")
    return float(size), "si" if metric else "us"


def inches(mm):
    """11 1/2, or 0.04 when it is not a fraction found on a tape."""
    exact = mm / 25.4
    for bottom in (16, 32, 64):
        top = round(exact * bottom)
        if abs(exact * bottom - top) < 1e-3:
            whole, part = divmod(Fraction(top, bottom), 1)
            return " ".join(filter(None, [str(whole) if whole or not part else "", str(part) if part else ""]))
    return f"{exact:,.3f}".rstrip("0").rstrip(".")


def us(mm, unit="in"):
    """11 1/2" or, for things measured in feet, 12'-6 1/2"."""
    feet, rest = divmod(round(mm / 25.4, 6), 12)
    if unit == "ft" and feet:
        return f"{int(feet):,}'-{'0 ' if 0 < rest < 1 else ''}{inches(rest * 25.4)}\""
    return inches(mm) + '"'


def si(mm):
    return f"{mm:,.0f} mm" if mm >= 100 and abs(mm - round(mm)) > 1e-6 else f"{mm:,.1f}".removesuffix(".0") + " mm"


def write(mm, unit, system):
    return si(mm) if system == "si" else us(mm, unit)


def cut_length(mm, system):
    """For cutting: to the next 1/8 in or whole millimetre."""
    from math import ceil
    step = 1 if system == "si" else 25.4 / 8
    return write(ceil(mm / step - 1e-6) * step, "ft", system)


def area(mm2):
    return f"{mm2 / 92903.04:,.1f} sq ft ({mm2 / 1e6:,.1f} m²)"


def cell(mm, unit, system):
    """What to put in FreeCAD's spreadsheet, in the unit the person used."""
    if system == "si":
        return f"{mm:.10g} mm"
    feet = round(mm / 304.8, 10)
    return f"{feet:g} ft" if unit == "ft" and round(feet, 3) == feet else f"{mm / 25.4:.10g} in"
