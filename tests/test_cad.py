"""python3 -m unittest discover -s tests        Works in a home folder of its own and opens no window."""
import contextlib
import glob
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import xmlrpc.client
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.dont_write_bytecode = True
from cad import command, sizes  # noqa: E402
from cad.templates import TEMPLATES  # noqa: E402

WRAPS = ("column-wrap", "beam-u-wrap", "slab-strips", "beam-strip")
# One of each, and every feature that can be left out. Small numbers of strips keep it quick.
EXAMPLES = {
    "column": ("column-wrap", "width=11.5in depth=11.5in height=24ft plies=2"),
    "column-long-lap": ("column-wrap", "width=11.5in depth=16in height=6ft plies=3 lap=14in corner=1in start=1ft column=9ft"),
    "column-round": ("column-wrap", "diameter=24in height=10ft plies=3 lap=12in"),
    "beam-strips": ("beam-u-wrap", "width=12in depth=24in length=6ft plies=1 strip-width=12in strip-spacing=18in"),
    "beam-full": ("beam-u-wrap", "width=12in depth=24in length=20ft plies=1"),
    "slab": ("slab-strips", "width=12ft length=20ft thickness=8in strip-width=12in strip-spacing=24in plies=1"),
    "strip": ("beam-strip", "width=12in depth=24in length=20ft strip-width=10in strip-length=18ft plies=2"),
    "plate": ("plate", "width=12in height=9in thickness=3/4in hole=13/16in edge=1.5in across=3 up=2"),
    "plate-one-hole": ("plate", "width=4in height=4in thickness=1/2in hole=1in across=1 up=1"),
    "flange": ("flange", "diameter=9in thickness=15/16in bolt-circle=7.5in holes=8 hole=3/4in bore=4.5in"),
    "flange-metric": ("flange", "diameter=80mm thickness=10mm bolt-circle=60mm holes=4 hole=6.6mm fillet=1mm"),
    "bracket": ("angle-bracket", "leg=4in other-leg=6in thickness=3/8in length=8in hole=13/16in gage=2.5in end=1.5in"),
    "bracket-one-hole": ("angle-bracket", "leg=4in thickness=3/8in length=3in hole=13/16in gage=2.5in holes=1"),
}


def scratch():
    return tempfile.TemporaryDirectory(prefix="cad-test-", dir=os.environ.get("TMPDIR") or os.path.expanduser("~/.cache"))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def tool(home, *words, path=None):
    """Run the real command in its own home. Returns exit code, output, errors."""
    env = {"HOME": home, "PATH": path or os.environ["PATH"], "LANG": "C.UTF-8", "TMPDIR": home}
    done = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "cad"), *words], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout, done.stderr


class Sizes(unittest.TestCase):
    def test_ways_to_write_a_size(self):
        for text, inches in {"11.5in": 11.5, "24ft": 288, "12'-6\"": 150, "3/8in": .375, "12'-6 1/2\"": 150.5, "1-1/2in": 1.5, "1 1/2 inches": 1.5, "12ft6in": 150,
                             "12 ft 6 1/2 in": 150.5, "11½\"": 11.5, "12’6”": 150, "٣/٨ in": .375, "1,200 mm": 1200 / 25.4, "2.5 m": 2500 / 25.4, "6''": 6,
                             "7": 7, ".5": .5}.items():
            with self.subTest(text):
                self.assertAlmostEqual(sizes.read(text, "in")[0], inches * 25.4)
        self.assertAlmostEqual(sizes.read("24", "ft")[0], 24 * 304.8)
        self.assertEqual([sizes.read(t, "in")[1] for t in ("80mm", "3in", "3")], ["si", "us", "us"])

    def test_what_is_not_a_size(self):
        for text in ("", "abc", "-3in", "5 kg", "11,5in", "1/0in", "2000ft", "6in 12ft", "1e3in", "3 apples"):
            with self.subTest(text), self.assertRaises(ValueError):
                sizes.read(text, "in")

    def test_how_sizes_are_written(self):
        for mm, unit, words in ((292.1, "in", '11 1/2"'), (12.7, "in", '1/2"'), (1.016, "in", '0.04"'), (7315.2, "ft", "24'-0\""), (3822.7, "ft", "12'-6 1/2\""),
                                (1524 + 15.875, "ft", "5'-0 5/8\""), (203.2, "ft", '8"')):
            self.assertEqual(sizes.us(mm, unit), words)
        self.assertEqual([sizes.si(n) for n in (292.1, 6.6, 80, 7315.2)], ["292 mm", "6.6 mm", "80 mm", "7,315 mm"])
        self.assertEqual(sizes.cut_length(2219.5, "us"), "7'-3 1/2\"")      # up to the next 1/8, never short


class Asking(unittest.TestCase):
    def refuse(self, template, words, *expected):
        with self.assertRaises(command.Problem) as caught:
            command.resolve(TEMPLATES[template], words.split())
        self.assertEqual(caught.exception.code, 2)
        for words in expected:
            self.assertIn(words, str(caught.exception))

    def test_plies_are_never_chosen(self):
        for name in WRAPS:
            without = re.sub(r"plies=\d+", "", TEMPLATES[name].example)
            self.refuse(name, without, "How many plies?", "design")

    def test_every_example_works_and_says_what_was_assumed(self):
        for template in TEMPLATES.values():
            command.resolve(template, template.example.split())
        given, assumed, system = command.resolve(TEMPLATES["column-wrap"], "width=11.5 depth=11.5 height=24 plies=2".split())
        self.assertEqual((assumed, system), (["lap", "corner", "ply-thickness", "start"], "us"))
        self.assertAlmostEqual(given["height"], 24 * 304.8)                  # a plain height is in feet, a plain width in inches

    def test_names_people_use(self):
        words = ["w=12", "in", "h", "=", "1", "ft", "t=3/4", "hole", "dia=1in", "edge=2"]
        self.assertRaises(command.Problem, command.resolve, TEMPLATES["plate"], words)         # "hole dia" is two words
        given = command.resolve(TEMPLATES["plate"], ["w=12", "in", "h", "=", "1", "ft", "t=3/4", "hole-dia=1in", "Edge=2"])[0]
        self.assertAlmostEqual(given["height"], 304.8)
        self.assertEqual(command.template_for("Angle").key, "angle-bracket")
        self.assertEqual(command.template_for("column wrap").key, "column-wrap")

    def test_impossible_shapes(self):
        plate = "width=12 height=12 thickness=1 hole=1 "
        self.refuse("plate", plate + "edge=0.4", "edge of the plate")
        self.refuse("plate", plate + "edge=1.5 across=12", "into each other")
        self.refuse("plate", plate + "edge=2 edge=3", "given twice")
        self.refuse("plate", plate + "edge=2 color=red", "no size called")
        self.refuse("plate", "12x12", "name=size")
        self.refuse("plate", "width=0", "more than zero")
        self.refuse("column-wrap", "d=12 height=9 plies=1", "depth or diameter")
        self.refuse("column-wrap", "width=12 height=9 plies=1", "How big")
        self.refuse("column-wrap", "width=12 depth=12 height=9 plies=1 lap=30", "half way")
        self.refuse("column-wrap", "width=12 depth=12 height=9 plies=1 column=8", "past the top")
        self.refuse("column-wrap", "width=12 depth=12 height=9 plies=1.5", "whole number")
        self.refuse("beam-u-wrap", "width=12 depth=12 length=9 plies=1 strip-width=12", "both strip-width and strip-spacing")
        self.refuse("slab-strips", "width=12 length=9 thickness=8 strip-width=12 strip-spacing=10 plies=1", "center to center")
        self.refuse("flange", "diameter=9 thickness=1 bolt-circle=8.5 holes=4 hole=1", "outside edge")
        self.refuse("angle-bracket", "leg=4 thickness=1/2 length=8 hole=1 gage=.75 end=2", "other leg")

    def test_areas_are_the_ones_the_quote_uses(self):
        """Fabric, concrete, and fabric by coverage (sq ft), from the quote builder's FRP formulas, version 2, for the same sizes."""
        for template, words, fabric, concrete, coverage in (
                ("column-wrap", "width=11.5 depth=11.5 height=24 plies=2", 216.00, 92.00, None),
                ("column-wrap", "diameter=24 height=10 plies=3 lap=12in", 218.50, 62.83, None),
                ("beam-u-wrap", "width=12 depth=24 length=20 plies=1", 100.00, 100.00, None),
                ("beam-u-wrap", "width=12 depth=24 length=20 plies=1 strip-width=12 strip-spacing=18", 65.00, 65.00, 66.67),  # 13 whole strips
                ("slab-strips", "width=12 length=20 thickness=8 strip-width=12 strip-spacing=24 plies=1", 120.00, 120.00, 120.00),
                ("beam-strip", "width=12 depth=24 length=20 strip-width=10 strip-length=18 plies=2", 30.00, 15.00, None)):
            with self.subTest(template + " " + words):
                t = TEMPLATES[template]
                s = command.resolve(t, words.split())[0]
                around, length = t.around(s)[0], t.covered(s)
                self.assertAlmostEqual((around + s.get("lap", 0)) * length * s["plies"] / 304.8 ** 2, fabric, 2)
                self.assertAlmostEqual(around * length / 304.8 ** 2, concrete, 2)
                if coverage:
                    self.assertAlmostEqual(t.by_coverage(s) * s["plies"] / 304.8 ** 2, coverage, 2)

    def test_one_hole_goes_in_the_middle(self):
        given = command.resolve(TEMPLATES["plate"], "width=4 height=6 thickness=1 hole=1 across=1 up=1".split())[0]
        self.assertEqual([round(given[k] / 25.4, 6) for k in ("edge", "edge-up")], [2, 3])
        self.refuse("plate", "width=4 height=6 thickness=1 hole=1 across=1", "edge-up=")
        self.refuse("plate", "width=4 height=6 thickness=1 hole=1", "(edge=)")

    def test_file_names(self):
        self.assertEqual(command.file_name("../../etc/passwd"), "etc-passwd")
        self.assertEqual(command.file_name('کالم C-4 "east"/2'), "کالم C-4-east-2")
        self.assertLessEqual(len(command.file_name("ی" * 400).encode()), 150)


class TheCommand(unittest.TestCase):
    def test_answers_without_freecad(self):
        with scratch() as home:
            code, out, _ = tool(home, "list", "--json", path=home)
            self.assertEqual((code, {t["name"] for t in json.loads(out)["templates"]}), (0, set(TEMPLATES)))
            for words, expected, says in ((["--help"], 0, ""), ([], 2, ""), (["list"], 0, ""), (["list", "plate"], 0, ""), (["make", "plate", "--help"], 0, ""),
                                          (["make"], 2, "Which one"), (["make", "plaet"], 2, "Did you mean plate"), (["make", "plate"], 2, "Give the sizes"),
                                          (["chek"], 2, "cad check"), (["check"], 2, "Which file"), (["check", "no such.FCStd"], 1, "no file"),
                                          (["make", "plate", "--job"], 2, "needs a value"), (["open"], 1, "not installed"),
                                          (["make", "plate", *EXAMPLES["plate"][1].split()], 1, "not installed")):
                with self.subTest(words):
                    code, out, error = tool(home, *words, path=home)
                    self.assertEqual(code, expected, error)
                    self.assertIn(says, error)
                    self.assertNotIn("Traceback", error)
            self.assertFalse(os.path.exists(os.path.join(home, "Designs", "plate.pdf")))


@unittest.skipUnless(shutil.which("freecadcmd") and shutil.which("rsvg-convert"), "needs freecad and librsvg")
class InFreeCAD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Every example in one FreeCAD run."""
        cls.folder = scratch()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.work = cls.folder.name
        cls.jobs = [command.request(TEMPLATES[template], words.split(), file=name, job="Job & <co> بلاک", paper="b" if name == "slab" else "letter")
                    for name, (template, words) in EXAMPLES.items()]
        os.environ["XDG_CACHE_HOME"] = cls.work
        cls.addClassCleanup(os.environ.pop, "XDG_CACHE_HOME")
        cls.made = dict(zip(EXAMPLES, command.freecad(cls.jobs, cls.work)))

    def at(self, name):
        return os.path.join(self.work, name)

    def test_all_are_made(self):
        for name, result in self.made.items():
            with self.subTest(name):
                self.assertNotIn("problem", result, result.get("trace"))
                self.assertGreater(os.path.getsize(self.at(name + ".step")), 5000)
                looks = zipfile.ZipFile(self.at(name + ".FCStd")).read("GuiDocument.xml").decode()
                self.assertIn('"Visibility" type="App::PropertyBool"><Bool value="true"/>', looks)    # else it opens empty

    def test_the_drawings(self):
        for job in self.jobs:
            with self.subTest(job["file"]):
                drawing = self.at(job["file"])
                subprocess.run(["rsvg-convert", "--format=pdf", "--output", drawing + ".pdf", drawing + ".svg"], check=True)
                if not shutil.which("pdftotext"):
                    continue
                said = subprocess.run(["pdftotext", "-layout", drawing + ".pdf", "-"], capture_output=True, text=True, check=True).stdout
                for words in ("Not for construction until checked by the engineer of record.", job["title"], job["date"], "SCALE", "Job & <co>"):
                    self.assertIn(words, said)
        for name, words in (("column", "Column wrap, 11 1/2&quot; x 11 1/2&quot;"), ("plate", "6 holes: ⌀13/16&quot;"), ("flange-metric", "⌀60 mm bolt circle")):
            self.assertIn(words, read(self.at(name + ".svg")))

    def test_the_quantities(self):
        self.assertEqual(self.made["column"]["quantities"][0], ["Fabric", "216.0 sq ft (20.1 m²), 2 plies, before waste"])
        plate = 12 * 9 * .75 - 6 * 3.14159265 / 4 * .8125 ** 2 * .75                        # cubic inches
        self.assertEqual(self.made["plate"]["quantities"][0][1].split()[0], f"{plate * 490 / 1728:.1f}")

    def test_every_size_changes_the_model(self):
        """And a model with a hole size that is tied to nothing is caught, as in the flange that started this."""
        with zipfile.ZipFile(self.at("plate.FCStd")) as good, zipfile.ZipFile(self.at("loose.FCStd"), "w") as loose:
            for name in good.namelist():
                data = good.read(name)
                if name == "Document.xml":
                    data, cuts = re.subn(rb'<Expression path="\.?Constraints\.Hole" [^>]*/>', b"", data)
                    self.assertEqual(cuts, 1)
                    data = re.sub(rb'<ExpressionEngine count="3"(?=[^>]*>(?:\s*<Expression [^>]*/>){2}\s*</ExpressionEngine>)', b'<ExpressionEngine count="2"', data)
                loose.writestr(name, data)
        names = [*EXAMPLES, "loose"]

        def check(some):
            work = tempfile.mkdtemp(dir=self.work)
            return dict(zip(some, command.freecad([{"do": "check", "path": self.at(n + ".FCStd")} for n in some], work)))

        with ThreadPoolExecutor(2) as two:
            results = {k: v for part in two.map(check, (names[::2], names[1::2])) for k, v in part.items()}
        for name, result in results.items():
            with self.subTest(name):
                self.assertTrue(result.get("sound"), result)
                dead = [s["name"] for s in result["sizes"] if not (s["changes"] and s["sound"])]
                self.assertEqual(dead, ["Hole"] if name == "loose" else [])
                if name != "loose":
                    template, job = TEMPLATES[EXAMPLES[name][0]], next(j for j in self.jobs if j["file"] == name)
                    self.assertEqual([s["name"] for s in result["sizes"]], [s.name for s in template.sizes if s.key in job["sizes"]])

    def test_filing(self):
        """The whole command: into a job, never over an older drawing, the PDF named last."""
        with scratch() as home:
            os.makedirs(os.path.join(home, "bin"))
            job = os.path.join(home, "Jobs", "Elm's \"بلاک\"")
            os.makedirs(job)
            with open(os.path.join(home, "bin", "job"), "w") as f:
                f.write(f"#!/bin/bash\n[[ $1 == path && $2 == elm ]] && ls -d \"$HOME\"/Jobs/Elm* || {{ echo 'There is no job called that.' >&2; exit 1; }}\n")
            os.chmod(f.name, 0o755)
            path = os.path.join(home, "bin") + ":" + os.environ["PATH"]
            words = ["make", *([EXAMPLES["plate-one-hole"][0]] + EXAMPLES["plate-one-hole"][1].split()), "--job", "elm"]
            for expected in ("plate.pdf", "plate-r2.pdf"):
                code, out, error = tool(home, *words, path=path)
                self.assertEqual((code, out.splitlines()[-1]), (0, os.path.join(job, "Drawings", expected)), error)
            self.assertEqual(len(os.listdir(os.path.join(job, "Drawings"))), 6)
            self.assertEqual(tool(home, *words[:-1], "oak", path=path)[0], 1)
            self.assertEqual(os.listdir(os.path.join(home, ".cache", "hydro", "cad")), ["freecad"])      # no leftovers
            self.assertFalse(os.path.exists(os.path.join(home, ".config")))                             # his FreeCAD settings are not touched
            with open(os.path.join(home, "bad.FCStd"), "w") as f:
                f.write("not a model")
            code, _, error = tool(home, "check", f.name, path=path)
            self.assertEqual(code, 1)
            self.assertIn("cannot read bad.FCStd", error)


class TheControlAddOn(unittest.TestCase):
    def test_install_and_undo(self):
        with scratch() as folder:
            home, bin_ = os.path.join(folder, "my home"), os.path.join(folder, "bin")
            os.makedirs(home)
            os.makedirs(bin_)
            for name, does in (("freecadcmd", 'printf "\\n%s\\n" "$HOME/.local/share/FreeCAD/v9-9/"'), ("uvx", "exit 1"), ("pgrep", "exit 1")):
                with open(os.path.join(bin_, name), "w") as f:
                    f.write(f"#!/bin/bash\n{does}\n")
                os.chmod(f.name, 0o755)

            def install(*words):
                env = {"HOME": home, "PATH": bin_ + ":" + os.environ["PATH"], "TMPDIR": folder}
                return subprocess.run([os.path.join(ROOT, "install.sh"), *words], env=env, capture_output=True, text=True)

            data = os.path.join(home, ".local/share/FreeCAD/v9-9")                          # whatever version FreeCAD says it is
            settings, config = os.path.join(data, "freecad_mcp_settings.json"), os.path.join(home, ".local/share/jarvis/freecad-mcp.json")
            os.makedirs(data)
            with open(settings, "w") as f:                                                  # as the first installer left it: no key, readable by all
                f.write('{"remote_enabled": true, "auto_start_rpc": true, "auth_token": ""}')
            done = install()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("needs internet", done.stderr)
            keys = [json.loads(read(settings))["auth_token"], json.loads(read(config))["mcpServers"]["freecad"]["env"]["FREECAD_MCP_TOKEN"]]
            self.assertEqual(keys[0], keys[1])
            self.assertGreater(len(keys[0]), 40)
            self.assertFalse(json.loads(read(settings))["remote_enabled"])
            self.assertEqual([stat.S_IMODE(os.stat(p).st_mode) for p in (settings, config)], [0o600, 0o600])
            self.assertTrue(os.path.isfile(os.path.join(data, "Mod/FreeCADMCP/InitGui.py")))
            self.assertEqual(subprocess.run([os.path.join(home, ".local/bin/cad"), "list"], capture_output=True).returncode, 0)
            self.assertEqual(install("--control").returncode, 0)
            self.assertEqual(json.loads(read(settings))["auth_token"], keys[0])              # an open FreeCAD still knows the key
            self.assertEqual(install("--undo").returncode, 0)
            left = [p for p in glob.glob(home + "/**", recursive=True, include_hidden=True) if not os.path.isdir(p)]
            self.assertEqual(left, [])

    def test_the_pinned_server_refuses_without_the_key(self):
        """The add-on's own server class, with a stand-in for FreeCAD's message window."""
        console = types.SimpleNamespace(PrintWarning=lambda text: None)
        sys.modules["FreeCAD"] = types.SimpleNamespace(Console=console)
        sys.path.insert(0, os.path.join(ROOT, "freecad-mcp-addon", "FreeCADMCP", "rpc_server"))
        self.addCleanup(sys.path.pop, 0)
        self.addCleanup(sys.modules.pop, "FreeCAD")
        import ip_filter
        server = ip_filter.FilteredXMLRPCServer(("127.0.0.1", 0), auth_token="right", allow_none=True, logRequests=False)
        self.addCleanup(server.server_close)
        server.register_function(lambda: True, "ping")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def ping(*headers):
            with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{server.server_address[1]}", headers=headers) as proxy:
                return proxy.ping()

        with contextlib.redirect_stderr(io.StringIO()):
            for wrong in ((), (("Authorization", "Bearer wrong"),)):
                with self.assertRaises(xmlrpc.client.ProtocolError) as caught:
                    ping(*wrong)
                self.assertEqual(caught.exception.errcode, 401)
            self.assertTrue(ping(("Authorization", "Bearer right")))

    def test_one_pinned_version(self):
        """The server and the add-on are from the same commit."""
        pins = {re.search(r"\b[0-9a-f]{40}\b", read(os.path.join(ROOT, name)))[0] for name in ("freecad-mcp.json", "freecad-mcp-addon/README.md", "NOTICE")}
        self.assertEqual(len(pins), 1)


if __name__ == "__main__":
    unittest.main()
