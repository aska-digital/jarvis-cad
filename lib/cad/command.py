"""The cad command: reads what was asked, has FreeCAD do it, and files the result."""
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from . import sizes
from .templates import TEMPLATES

HELP = """cad: parametric details with a drawing, made without opening FreeCAD

  cad list                      what it can make, with the sizes each one needs
  cad list plate                one of them in full
  cad make plate width=12in height=12in thickness=3/4in hole=13/16in edge=1.5in
                                make it: a FreeCAD model, a STEP file and a drawing (PDF)
     --job NAME                 file it in that job's Drawings folder, else in ~/Designs
     --title "Base plate BP-1"  the title on the drawing, also used for the file name
     --sheet b                  draw on 11 x 17 instead of letter
  cad check FILE.FCStd          does every size in a model really change it?
  cad open [FILE]               open FreeCAD, with a file if you name one

Sizes: 11.5in, 3/8in, 24ft, 12ft6in, "12'-6 1/2\\"", 300mm. A plain number is in the unit cad list shows.
Nothing is ever written over: a second one is called plate-r2, then plate-r3.
Exit: 0 done, 1 could not (it says why), 2 not understood."""


class Problem(Exception):
    """Something to tell the person, in one sentence. code: the exit code."""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.code = code


# ---- What was asked

def options(argv, flags, valued):
    known, rest, argv = {}, [], list(argv)
    while argv:
        word = argv.pop(0)
        name, equals, value = word[2:].partition("=") if word.startswith("--") else ("help" if word == "-h" else "", "", "")
        if name in flags and not equals:
            known[name] = True
        elif name in valued:
            if not equals and not argv:
                raise Problem(f"--{name} needs a value after it.", 2)
            known[name] = value if equals else argv.pop(0)
        elif word.startswith("--"):
            raise Problem(f"I do not know {word.split('=')[0]}. See: cad --help", 2)
        else:
            rest.append(word)
    return known, rest


def closest(word, choices):
    import difflib
    return next(iter(difflib.get_close_matches(word, choices, 1, 0.5)), None)


def template_for(name):
    key = re.sub(r"[\s_]+", "-", name.strip().lower())
    hits = [k for k in TEMPLATES if k == key] or [k for k in TEMPLATES if key and k.startswith(key)] or [k for k in TEMPLATES if len(key) > 2 and key in k]
    if len(hits) == 1:
        return TEMPLATES[hits[0]]
    if hits:
        raise Problem(f"Which one: {' or '.join(hits)}?", 2)
    near = closest(key, TEMPLATES)
    raise Problem(f"I cannot make “{name}”." + (f" Did you mean {near}?" if near else "") + f" I can make: {', '.join(TEMPLATES)}.", 2)


def size_for(template, name):
    key = re.sub(r"[\s_]+", "-", name.lower())
    hits = [s for s in template.sizes if key == s.key or key == s.key.replace("-", "") or key in s.also] or [s for s in template.sizes if s.key.startswith(key)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise Problem(f"“{name}” could be {' or '.join(s.key for s in hits)}. Which one?", 2)
    near = closest(key, [s.key for s in template.sizes])
    raise Problem(f"{template.title} has no size called “{name}”." + (f" Did you mean {near}?" if near else "") + f" It has: {', '.join(s.key for s in template.sizes)}.", 2)


def count_from(text, size):
    found = re.fullmatch(r"(\d{1,4})\s*[a-z]*", sizes.plain(text))
    if not found or int(found[1]) < 1:
        raise Problem(f"{size.label} must be a whole number, 1 or more, not “{text}”.", 2)
    most = 50 if size.key == "plies" else 200
    if int(found[1]) > most:
        raise Problem(f"{found[1]} is too many for {size.label.lower()}. The most is {most}.", 2)
    return int(found[1])


def pairs(words):
    """[("width", "12 in"), ...] from width=12in, width = 12 in, or either in quotes."""
    text = " ".join(words)
    found = list(re.finditer(r"(?:^|(?<=\s))([^\W\d][\w-]*)\s*=", text))
    if text.strip() and (not found or text[:found[0].start()].strip()):
        stray = text[:found[0].start()].strip() if found else text.strip()
        raise Problem(f"I do not understand “{stray}”. Give sizes as name=size, such as width=12in.", 2)
    return [(m[1], text[m.end():after.start() if after else None].strip()) for m, after in zip(found, found[1:] + [None])]


def resolve(template, words):
    """All the sizes in millimetres, the names of the assumed ones, and whether the drawing is in US or SI units."""
    given, systems = {}, []
    for name, value in pairs(words):
        size = size_for(template, name)
        if size.key in given:
            raise Problem(f"{size.label} is given twice.", 2)
        if size.unit == "count":
            given[size.key] = count_from(value, size)
            continue
        try:
            given[size.key], system = sizes.read(value, size.unit)
        except ValueError as error:
            raise Problem(f"{size.label}: {error}", 2) from None
        if not given[size.key] and size.key != "start":
            raise Problem(f"{size.label} must be more than zero.", 2)
        systems.append(system)
    assumed = [s for s in template.sizes if s.default and s.key not in given]
    for size in assumed:
        given[size.key] = int(size.default) if size.unit == "count" else sizes.read(size.default, size.unit)[0]
    try:
        template.follow(given)
    except KeyError:
        pass                                                  # it follows from one that is missing
    missing = [s for s in template.sizes if s.needed and s.key not in given] or [s for s in template.sizes if s.follows and s.key not in given]
    if [s.key for s in missing] == ["plies"]:
        raise Problem("How many plies? That comes from the design, so I do not choose it. Add plies=1, or the number in the design.", 2)
    if missing:
        ask = " Plies come from the design, so I do not choose them." if any(s.key == "plies" for s in missing) else ""
        raise Problem(f"Still needed: {', '.join(f'{s.label.lower()} ({s.key}=)' for s in missing)}.{ask}\nFor example: cad make {template.key} {template.example}", 2)
    if wrong := template.check(given):
        raise Problem(wrong, 2)
    return given, [s.key for s in assumed if s.key in given], "si" if systems.count("si") > len(systems) / 2 else "us"


# ---- FreeCAD, without its window

def freecad(jobs, work, timeout=180):
    """Have freecadcmd do the jobs, in a settings folder of its own so the person's FreeCAD is not touched."""
    program = shutil.which("freecadcmd") or shutil.which("FreeCADCmd")
    if not program:
        raise Problem("FreeCAD is not installed on this computer, so I cannot make this. Its package is called freecad.")
    with open(os.path.join(work, "request.json"), "w", encoding="utf-8") as f:
        json.dump(jobs, f)
    own = os.path.join(cache(), "freecad")
    os.makedirs(own, exist_ok=True)
    env = {**os.environ, "CAD_WORK": work, "FREECAD_USER_HOME": own, "TMPDIR": work, "FREECAD_USER_TEMP": work, "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    try:
        done = subprocess.run([program, os.path.join(os.path.dirname(os.path.realpath(__file__)), "worker.py")], env=env, cwd=work, timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        raise Problem(f"FreeCAD took longer than {timeout // 60} minutes, so I stopped it.") from None
    try:
        with open(os.path.join(work, "result.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        log = keep_log(done.stdout.decode(errors="replace"))
        raise Problem(f"FreeCAD stopped before it finished. What it said is in {log}") from None


def cache():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "hydro", "cad")


def keep_log(text):
    path = os.path.join(cache(), "last-problem.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def workshop():
    os.makedirs(cache(), exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="work-", dir=cache())


# ---- cad make

def folder_for(job):
    """The folder for the files, and the job's name."""
    if job is None:
        return os.path.expanduser("~/Designs"), ""
    program = shutil.which("job") or os.path.expanduser("~/.local/bin/job")
    if not os.access(program, os.X_OK):
        raise Problem("Jobs are not set up on this computer. Leave out --job, and the files go to ~/Designs.")
    said = subprocess.run([program, "path", job], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    path = said.stdout.strip()
    if said.returncode or not os.path.isdir(path):
        raise Problem(said.stderr.strip() or f"I cannot find the job “{job}”.", 2 if said.returncode == 2 else 1)
    return os.path.join(path, "Drawings"), os.path.basename(path)


def file_name(text):
    """A plain file name. Any language stays; signs, slashes and hidden marks go."""
    import unicodedata
    text = "".join(c if c.isalnum() or c in "-_. " or unicodedata.category(c)[0] == "M" or c in "\u200c\u200d" else "-" for c in unicodedata.normalize("NFC", text))
    text = re.sub(r"[\s-]*-[\s-]*", "-", re.sub(r"\s+", " ", text)).strip(" .-")
    while len(text.encode()) > 150:
        text = text[:-1].rstrip(" .-")
    return text


ENDINGS = (".FCStd", ".step", ".pdf")


def free_name(folder, name):
    number, free = 1, name
    while any(os.path.lexists(os.path.join(folder, free + ending)) for ending in ENDINGS):
        number += 1
        free = f"{name}-r{number}"
    return free


def request(template, words, title=None, job="", file=None, paper="letter"):
    """What the worker needs to make one detail."""
    given, assumed, system = resolve(template, words)
    table = [(s.label, *((str(given[s.key]), "") if s.unit == "count" else (sizes.us(given[s.key], s.unit), sizes.si(given[s.key]))), s.key in assumed)
             for s in template.sizes if s.key in given]
    return {"do": "make", "template": template.key, "sizes": given, "system": system, "table": table, "paper": paper, "job": job,
            "title": title or template.heading(given, system), "date": time.strftime("%Y-%m-%d"), "file": file or template.key}


def make(argv):
    known, rest = options(argv, ("help",), ("job", "title", "sheet"))
    if not rest:
        raise Problem(f"Which one? I can make: {', '.join(TEMPLATES)}. For example: cad make plate {TEMPLATES['plate'].example}", 2)
    template = template_for(rest[0])
    if known.get("help") or not rest[1:]:
        print(described(template, True))
        if known.get("help"):
            return 0
        raise Problem(f"Give the sizes after the name, such as: cad make {template.key} {template.example}", 2)
    paper = {"letter": "letter", "a": "letter", "b": "b", "ansi-b": "b", "11x17": "b", "tabloid": "b"}.get(known.get("sheet", "letter").lower())
    if not paper:
        raise Problem("The sheet can be letter or b (11 x 17).", 2)
    title = "".join(c for c in " ".join(known.get("title", "").split()) if c.isprintable() or c in "\u200c\u200d")
    draft = request(template, rest[1:], title, paper=paper)        # all the questions first, before anything is started
    if not shutil.which("rsvg-convert"):
        raise Problem("The drawing needs rsvg-convert, which is not installed. Its package is called librsvg.")
    folder, job = folder_for(known.get("job"))
    os.makedirs(folder, exist_ok=True)
    name = free_name(folder, file_name(title) or template.key)
    with workshop() as work:
        # The worker uses a plain name; the file gets its real one here, whatever letters are in it.
        result, = freecad([{**draft, "job": job, "file": name}], work)
        if "problem" in result:
            raise Problem(f"I could not make this: {result['problem']}. The details are in {keep_log(result['trace'])}")
        base = os.path.join(work, name)
        drawn = subprocess.run(["rsvg-convert", "--format=pdf", "--output", base + ".pdf", base + ".svg"], capture_output=True, text=True, timeout=60)
        if drawn.returncode or not os.path.getsize(base + ".pdf"):
            raise Problem(f"The model is right, but the drawing failed: {drawn.stderr.strip()[:200]}")
        name = free_name(folder, name)
        paths = []
        try:
            for ending in ENDINGS:
                with open(base + ending, "rb") as made, open(os.path.join(folder, name + ending), "xb") as kept:
                    paths.append(kept.name)
                    shutil.copyfileobj(made, kept)
        except OSError:
            for path in paths:
                os.unlink(path)         # the disk is full: half a drawing is worse than none
            raise
    print(draft["title"])
    for label, us, si, assumed in draft["table"]:
        print(f"  {label}: {us}{f' ({si})' if si else ''}{'   not given: the usual value' if assumed else ''}")
    for label, words in result["quantities"]:
        print(f"{label}: {words}")
    print("Not for construction until checked by the engineer of record.")
    print("\n".join(paths))
    return 0


# ---- cad list, check, open

def described(template, full=False):
    lines = [f"{template.key}: {template.summary}"]
    if full:
        plain = {"in": "a plain number is inches", "ft": "a plain number is feet", "count": "a whole number"}
        for s in template.sizes:
            need = "needed" if s.needed else "optional" if s.optional else f"{s.default or s.follows} if not given"
            lines.append(f"  {s.key:<15}{s.label}: {'; '.join(filter(None, (need, plain[s.unit], s.help)))}")
    else:
        lines += [f"  needs: {', '.join(s.key for s in template.sizes if s.needed)}",
                  f"  can have: {', '.join(s.key + (f' ({s.default})' if s.default else '') for s in template.sizes if not s.needed)}"]
    return "\n".join([*lines, f"  cad make {template.key} {template.example}"])


def listing(argv):
    known, rest = options(argv, ("json",), ())
    chosen = [template_for(" ".join(rest))] if rest else list(TEMPLATES.values())
    if known.get("json"):
        print(json.dumps({"templates": [
            {"name": t.key, "summary": t.summary, "example": f"cad make {t.key} {t.example}", "parameters": [
                {"name": s.key, "label": s.label, "unit": s.unit, "required": s.needed, "default": s.default or s.follows, "help": s.help} for s in t.sizes]}
            for t in chosen]}, indent=1))
    else:
        print("\n\n".join(described(t, bool(rest)) for t in chosen))
        if not rest:
            print("\nAll of one: cad list plate")
    return 0


def model_given(rest, usage):
    """The file named. For a drawing (PDF) that cad made, the model beside it."""
    if not rest:
        raise Problem(usage, 2)
    path = os.path.abspath(os.path.expanduser(rest[0] if os.path.exists(rest[0]) else " ".join(rest)))
    if path.lower().endswith((".pdf", ".step")) and os.path.isfile(path.rpartition(".")[0] + ".FCStd"):
        path = path.rpartition(".")[0] + ".FCStd"
    if not os.path.isfile(path):
        raise Problem(f"There is no file {path}")
    return path


def check(argv):
    path = model_given(options(argv, (), ())[1], "Which file? For example: cad check ~/Designs/plate.FCStd")
    if not path.lower().endswith(".fcstd"):
        raise Problem("I can only check FreeCAD models, files that end in .FCStd.", 2)
    with workshop() as work:
        shutil.copyfile(path, os.path.join(work, "model.FCStd"))   # a copy, so the person's file cannot change
        result, = freecad([{"do": "check", "path": os.path.join(work, "model.FCStd")}], work)
    name = os.path.basename(path)
    if "problem" in result:
        raise Problem(f"FreeCAD cannot read {name}. It may be damaged, or made by a newer version.")
    if not result["solids"]:
        raise Problem(f"{name} has no solid part in it.")
    for size in result["sizes"]:
        print(f"{size['name']} = {size['value']}: " + ("does nothing" if not size["changes"] else "works" if size["sound"] else "changes the part, but breaks it"))
    dead, broken = ([s["name"] for s in result["sizes"] if s[k] is False] for k in ("changes", "sound"))
    if not result["sound"]:
        raise Problem(f"{name} has a broken shape. Open it in FreeCAD and look for a red mark in the tree.")
    if dead:
        raise Problem(f"Changing {', '.join(dead)} does not change the part in {name}.")
    if broken:
        raise Problem(f"The part in {name} breaks when {', '.join(broken)} changes a little.")
    if not result["sizes"]:
        raise Problem(f"The shape in {name} is sound, but it has no named sizes to change.")
    print(f"{name} is sound, and every size changes it.")
    return 0


def open_(argv):
    rest = options(argv, (), ())[1]
    path = model_given(rest, "") if rest else None
    if path and not path.lower().endswith((".fcstd", ".step", ".stp", ".stl", ".dxf", ".iges", ".igs", ".brep", ".ifc", ".obj", ".3mf")):
        raise Problem(f"FreeCAD does not open {os.path.basename(path)}. It opens .FCStd, .step, .stl, .dxf and .ifc files.", 2)
    program = shutil.which("freecad") or shutil.which("FreeCAD")
    if not program:
        raise Problem("FreeCAD is not installed on this computer. Its package is called freecad.")
    hydro = shutil.which("hydro") or os.path.expanduser("~/.local/bin/hydro")
    hydro = hydro if os.access(hydro, os.X_OK) else None
    is_open = path and subprocess.run(["pgrep", "-u", str(os.getuid()), "-xi", "freecad"], stdout=subprocess.DEVNULL).returncode == 0
    if path or not hydro:
        # A FreeCAD that is already open takes the file instead of starting a second one.
        start = [program, *(["--single-instance", path] if path else [])]
        start = ["uwsm-app", "--", *start] if shutil.which("uwsm-app") else start
        subprocess.Popen(start, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if hydro and (is_open or not path):
        said = subprocess.run([hydro, "open", "cad"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if said.returncode:
            raise Problem(said.stderr.strip() or "FreeCAD did not open.")
    print(f"Opening {os.path.basename(path)} in FreeCAD." if path else "Opening FreeCAD.")
    return 0


COMMANDS = {"list": listing, "make": make, "check": check, "open": open_}


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0 if argv else 2
    try:
        if argv[0] not in COMMANDS:
            near = closest(argv[0], COMMANDS)
            raise Problem(f"I do not know “cad {argv[0]}”." + (f" Did you mean cad {near}?" if near else "") + " See: cad --help", 2)
        if argv[0] != "make" and {"-h", "--help"} & set(argv):
            print(HELP)
            return 0
        return COMMANDS[argv[0]](argv[1:])
    except Problem as problem:
        print(problem, file=sys.stderr)
        return problem.code
    except OSError as error:
        full = error.errno in (errno.ENOSPC, errno.EDQUOT)
        print("The disk is full. Delete something and try again." if full else f"{error.strerror}: {error.filename or ''}".strip(": "), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
