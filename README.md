# jarvis-cad

Two things for an engineer's Linux desktop with FreeCAD:

1. `cad` makes common details (FRP wraps and strips, plates, flanges, brackets) from a few sizes, in about a
   second, without opening FreeCAD. You get a FreeCAD model, a STEP file and a dimensioned drawing (PDF).
2. An add-on lets Jarvis control FreeCAD while its window is open, for parts that are not on the list.

## Use

    cad list                      what it can make, and the sizes each one needs
    cad make column-wrap width=11.5in depth=11.5in height=24ft plies=2
    cad make plate width=12in height=12in thickness=3/4in hole=13/16in edge=1.5in --job "Elm Street"
    cad check FILE.FCStd          does every size in a model really change it?
    cad open [FILE]               open FreeCAD

- Sizes: `11.5in`, `3/8in`, `24ft`, `12ft6in`, `"12'-6 1/2\""`, `300mm`. A plain number is in the unit `cad list plate` shows.
- Files go to the job's `Drawings` folder with `--job`, else to `~/Designs`. Nothing is written over: the next is `plate-r2`.
- `--title` sets the title and the file name. `--sheet b` draws on 11 x 17.
- To change a part later, make it again, or edit the values in the `Params` sheet in FreeCAD. Only `cad make` redraws the PDF.
- Plies are never chosen for you. Sizes you did not give are marked on the drawing. Every drawing says it is not
  for construction until the engineer of record has checked it. There is no strength or code check here.

Areas follow the quote builder's FRP rules: measured to the square corners, lap on every ply, no waste. For
strips the drawing counts whole strips, and says so when the quote's strip-width-over-spacing rule differs.

## Install

    sudo pacman -S --needed freecad uv librsvg
    ./install.sh            --undo takes it all away; --control sets up only the add-on

`cad` runs from a copy in `~/.local/share/jarvis-cad`. The add-on goes into the folder of the FreeCAD version that
is installed, so run `./install.sh` again when FreeCAD moves to a new version (1.1 to 1.2).

While FreeCAD is open the add-on listens on 127.0.0.1:9875 and can run any code as you. Loopback is shared by all
accounts on a computer, so the installer makes a random key and writes it to two files only you can read:
FreeCAD's `freecad_mcp_settings.json` and `~/.local/share/jarvis/freecad-mcp.json`. Without the key it answers 401.

## Inside

`lib/cad/`: `sizes` (reading and writing sizes), `templates` (the details), `model` (FreeCAD building blocks),
`sheet` (the drawing), `worker` (runs inside `freecadcmd`), `command`. To add a detail, add a class to `templates.py`.
The drawing is projected from the model and its dimensions are measured on it, so the two cannot disagree. `cad make`
stops if the area or the number of holes in the model is not what was asked for.

## Tests

    python3 -m unittest discover -s tests

About 20 seconds, no window, no internet. All templates are made in one FreeCAD run, then every size in every model
is changed to see that the part follows.

## Moving the add-on to a newer version

Pinned at 0.1.26. Upstream is at 0.1.35. Recommended, but as its own step with FreeCAD open to try it. For: it fixes
pictures of the model on Hyprland, undoes code that fails half way, updates its TLS and token libraries, and has a mode
without free code. Against: its protocol went from 1 to 8, so add-on and server must change together, Jarvis's list of
allowed tools needs a review, and `cad` gains nothing. The key works the same in both.
