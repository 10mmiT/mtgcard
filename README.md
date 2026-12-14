# mtgcard

Render **Magic: The Gathering** cards as ASCII/Unicode art right in your terminal.

Card data comes from the free [Scryfall API](https://scryfall.com/docs/api) —
no API key required. Cards are drawn as a fixed-width panel with Unicode
box-drawing characters, colored by the card's color identity, with optional
truecolor pixel-art of the actual card artwork.

```
╭────────────────────────────────────────╮
│Lightning Bolt                         R│
│Instant                                 │
├────────────────────────────────────────┤
│Lightning Bolt deals 3 damage to any    │
│target.                                 │
├────────────────────────────────────────┤
│"I am the god of thunder, the lord of   │
│the savage lightning..."                │
├────────────────────────────────────────┤
│LEB · C                                 │
╰────────────────────────────────────────╯
```

## Features

- **Fuzzy name search** via Scryfall's `cards/named?fuzzy=` endpoint.
- **Helpful 404s** — a typo (or a name that matches too many cards) shows
  "did you mean" suggestions from the autocomplete endpoint.
- **Color-coded frames** by color identity (white/blue/black/red/green,
  gold for multicolor, gray for colorless/artifact).
- **Mana symbols** like `{2}{W}{U}` rendered as compact colored glyphs, in the
  cost line and inline in rules text.
- **Planeswalkers** with highlighted `+N` / `-N` loyalty abilities.
- **Double-faced / modal** cards rendered side by side (or stacked on narrow
  terminals).
- **Split / adventure** cards handled gracefully.
- **`--art`** — downloads the card's art crop and renders it as terminal pixel
  art using ANSI half-block characters (`▀`) with 24-bit color, falling back to
  256-color mode automatically.
- **Local cache** in `~/.cache/mtgcard/` so repeat lookups don't hit the API.

## Requirements

- Python **3.9+**
- [`rich`](https://pypi.org/project/rich/) (installed automatically)
- [`Pillow`](https://pypi.org/project/Pillow/) — **optional**, only for `--art`

## Installation

### With pipx (recommended)

```bash
# core install
pipx install .

# include Pillow so --art works
pipx install ".[art]"
```

This puts an `mtgcard` command on your `PATH`.

### With pip

```bash
pip install ".[art]"     # or just "."  to skip art support
```

### Run directly (no install)

```bash
pip install rich Pillow
python mtgcard.py "Lightning Bolt"
```

## Usage

```
mtgcard [name ...] [--set CODE] [--art] [--no-color] [--random]
```

| Option        | Description                                                     |
|---------------|-----------------------------------------------------------------|
| `name`        | Card name (fuzzy matched). Quote names with spaces or `//`.      |
| `--set CODE`  | Pin to a printing (e.g. `lea`); with `--random`, pick from that set. |
| `--art`       | Show the card artwork as terminal pixel art above the panel.     |
| `--no-color`  | Disable all color output.                                        |
| `--random`    | Fetch a random card (ignores `name`).                            |
| `--version`   | Print version and exit.                                          |

### Examples

```bash
mtgcard "Lightning Bolt"
mtgcard "Jace, the Mind Sculptor"          # planeswalker
mtgcard "Delver of Secrets"                # double-faced
mtgcard "Fire // Ice"                      # split card
mtgcard "Black Lotus" --set lea --art      # pinned printing + artwork
mtgcard --random                           # surprise me
mtgcard --random --set lea                 # random card from Alpha
```

## Terminal art notes

`--art` frames the card's artwork **inside the panel** — between the title bar
and the type line, just like a real Magic card — with an `Illus. <artist>`
caption beneath it. It uses the upper-half-block character `▀`, packing two
vertical pixels into each character cell (foreground = top pixel, background =
bottom pixel).

- **Truecolor** (24-bit) is used when your terminal advertises it via the
  `COLORTERM=truecolor` (or `24bit`) environment variable.
- Otherwise rich **falls back to 256 or 16 colors** automatically.
- Art is **skipped** with `--no-color` or when output isn't a terminal
  (piped or redirected), since without color it is only block characters.
- If **Pillow isn't installed** or the card has **no image**, art is skipped
  with a short notice — the text panel still renders.

For double-faced cards each face frames its own art and artist. Split,
adventure and flip cards share one image, so it is shown once, on the first
face.

Downloaded art is cached next to the JSON in `~/.cache/mtgcard/`.

## Use it as your shell greeter

Show a random card every time you open a new terminal.

### Bash — `~/.bashrc`

Add to the end of the file:

```bash
# Greet me with a random Magic card in each new interactive shell
if [[ $- == *i* ]] && command -v mtgcard >/dev/null 2>&1; then
    mtgcard --random
fi
```

Add `--art` if you want the artwork too (needs Pillow + a truecolor terminal):

```bash
    mtgcard --random --art
```

Then reload:

```bash
source ~/.bashrc
```

### Zsh — `~/.zshrc`

```zsh
if [[ -o interactive ]] && command -v mtgcard >/dev/null 2>&1; then
    mtgcard --random
fi
```

### PowerShell — `$PROFILE`

```powershell
if (Get-Command mtgcard -ErrorAction SilentlyContinue) {
    mtgcard --random
}
```

> **Tip:** greeting on *every* shell hits the network each time. To greet only
> on the first login shell, put the snippet in `~/.bash_profile` (bash) or
> `~/.zprofile` (zsh) instead of the interactive rc file. The cache also keeps
> repeated non-random lookups instant.

## Cache

Card JSON and downloaded art live in `~/.cache/mtgcard/`, keyed by request and
valid for 7 days. Expired files are deleted automatically on the next run.
Random cards are never cached. Delete the directory any time to clear it:

```bash
rm -rf ~/.cache/mtgcard
```

## Troubleshooting

- **Garbled boxes / encoding errors on Windows when redirecting output:** the
  tool forces UTF-8 on stdout, but if you pipe to a file on legacy consoles you
  can also set `PYTHONIOENCODING=utf-8`.
- **Art looks blocky or wrong colors:** your terminal may not support
  truecolor. Set `COLORTERM=truecolor` if it actually does, or accept the
  256-color fallback.

## License

MIT
