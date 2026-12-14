#!/usr/bin/env python3
"""mtgcard - render Magic: The Gathering cards as Unicode art in the terminal.

Fetches card data from the Scryfall API and renders a fixed-width card panel
using Unicode box-drawing characters, colored by the card's color identity.

Usage:
    mtgcard "Lightning Bolt"
    mtgcard "Jace, the Mind Sculptor" --art
    mtgcard --random
    mtgcard "Fire // Ice" --set apc

Runnable directly (python mtgcard.py ...) or installable with pipx.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import textwrap
import time
from pathlib import Path
from typing import Optional
from urllib import error, parse, request

try:
    from rich.console import Console
    from rich.markup import escape
    from rich.text import Text
except ImportError:
    sys.stderr.write(
        "mtgcard requires the 'rich' library. Install it with:\n"
        "    pip install rich\n"
    )
    sys.exit(1)

# Pillow is optional - only needed for --art.
try:
    from PIL import Image

    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False

__version__ = "1.0.0"

API_BASE = "https://api.scryfall.com"
USER_AGENT = f"mtgcard/{__version__} (https://github.com/10mmiT/mtgcard)"
CACHE_DIR = Path(os.path.expanduser("~/.cache/mtgcard"))
CACHE_TTL = 60 * 60 * 24 * 7  # 7 days
PANEL_WIDTH = 40  # interior width in characters

# ---------------------------------------------------------------------------
# Color identity -> frame border style
# ---------------------------------------------------------------------------

# Map a card's color identity (a set of W/U/B/R/G) to a rich color for the
# frame border. Multicolor is gold, colorless/artifact is gray.
IDENTITY_COLORS = {
    frozenset("W"): "bright_white",
    frozenset("U"): "blue",
    frozenset("B"): "magenta",
    frozenset("R"): "red",
    frozenset("G"): "green",
    frozenset(): "grey62",
}

# Mana symbol -> (glyph, rich color). Generic/numeric handled separately.
MANA_COLORS = {
    "W": ("W", "bright_white"),
    "U": ("U", "blue"),
    "B": ("B", "magenta"),
    "R": ("R", "red"),
    "G": ("G", "green"),
    "C": ("C", "grey62"),
    "X": ("X", "grey85"),
    "Y": ("Y", "grey85"),
    "Z": ("Z", "grey85"),
    "S": ("❄", "cyan"),  # snow
    "T": ("⤵", "grey85"),  # tap
    "Q": ("⤴", "grey85"),  # untap
    "E": ("⚡", "yellow"),  # energy
}

RARITY_STYLE = {
    "common": "white",
    "uncommon": "bright_cyan",
    "rare": "yellow",
    "mythic": "dark_orange",
    "special": "magenta",
    "bonus": "magenta",
}


def frame_color(card: dict) -> str:
    """Pick the frame border color from a card's color identity."""
    identity = frozenset(card.get("color_identity") or [])
    if len(identity) >= 2:
        return "gold1"
    return IDENTITY_COLORS.get(identity, "grey62")


# ---------------------------------------------------------------------------
# Cache + network
# ---------------------------------------------------------------------------


def _cache_path(key: str, suffix: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return CACHE_DIR / f"{digest}{suffix}"


def _read_json_cache(key: str) -> Optional[dict]:
    path = _cache_path(key, ".json")
    if not path.exists():
        return None
    if time.time() - path.stat().st_mtime > CACHE_TTL:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _write_json_cache(key: str, data: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(key, ".json").write_text(
            json.dumps(data), encoding="utf-8"
        )
    except OSError:
        pass  # caching is best-effort


def prune_cache() -> None:
    """Delete cache files older than CACHE_TTL (best-effort)."""
    try:
        entries = list(CACHE_DIR.iterdir())
    except OSError:
        return
    cutoff = time.time() - CACHE_TTL
    for path in entries:
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


class MtgCardError(Exception):
    """A user-facing error: printed to stderr, exit code 1."""


def _http_get(url: str, accept: str = "application/json") -> bytes:
    req = request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": accept}
    )
    # Scryfall asks for ~50-100ms between requests; be polite.
    time.sleep(0.1)
    with request.urlopen(req, timeout=20) as resp:
        return resp.read()


def _api_get_json(url: str, cache_key: Optional[str] = None) -> dict:
    if cache_key:
        cached = _read_json_cache(cache_key)
        if cached is not None:
            return cached
    raw = _http_get(url)
    data = json.loads(raw)
    if cache_key and isinstance(data, dict):
        _write_json_cache(cache_key, data)
    return data


def autocomplete(name: str) -> list[str]:
    """Return Scryfall autocomplete suggestions for a partial name."""
    try:
        url = f"{API_BASE}/cards/autocomplete?q={parse.quote(name)}"
        data = json.loads(_http_get(url))
        return data.get("data", [])[:6]
    except (error.URLError, json.JSONDecodeError, OSError):
        return []


def fetch_card(
    name: Optional[str], set_code: Optional[str], random_card: bool
) -> dict:
    """Fetch a card from Scryfall, using the cache when possible.

    Raises MtgCardError with a friendly message on any failure.
    """
    if random_card:
        # Random cards are never cached (that would defeat the purpose).
        url = f"{API_BASE}/cards/random"
        if set_code:
            url += "?" + parse.urlencode({"q": f"set:{set_code.lower()}"})
        cache_key = None
    else:
        params = {"fuzzy": name}
        if set_code:
            params["set"] = set_code.lower()
        query = parse.urlencode(params)
        url = f"{API_BASE}/cards/named?{query}"
        cache_key = f"named:{query}"

    try:
        return _api_get_json(url, cache_key=cache_key)
    except error.HTTPError as exc:
        body = _error_body(exc)
        if exc.code == 404 and not random_card:
            _handle_not_found(name, body)
        details = body.get("details") or exc.reason
        raise MtgCardError(f"Scryfall API error ({exc.code}): {details}")
    except error.URLError as exc:
        raise MtgCardError(f"Network error: {exc.reason}")
    except json.JSONDecodeError:
        raise MtgCardError("Scryfall returned an invalid response.")


def _error_body(exc: error.HTTPError) -> dict:
    """Parse Scryfall's JSON error object from an HTTPError, if present."""
    try:
        data = json.loads(exc.read())
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError, ValueError):
        return {}


def _handle_not_found(name: Optional[str], body: dict) -> "None":
    console = Console(stderr=True, highlight=False)
    if body.get("type") == "ambiguous":
        console.print(
            f"[red]Too many cards match[/red] {escape(repr(name))}; "
            "be more specific."
        )
    else:
        console.print(f"[red]Card not found:[/red] {escape(repr(name))}")
    suggestions = autocomplete(name or "")
    if suggestions:
        console.print("[yellow]Did you mean:[/yellow]")
        for s in suggestions:
            console.print(f"  • {escape(s)}")
    raise SystemExit(1)


# ---------------------------------------------------------------------------
# Mana symbol rendering
# ---------------------------------------------------------------------------

_SYMBOL_RE = re.compile(r"\{([^}]+)\}")


def render_mana(text_str: str) -> Text:
    """Convert a string containing {X} mana symbols into a rich Text object,
    coloring each symbol glyph. Non-symbol text is left as-is."""
    out = Text()
    pos = 0
    for m in _SYMBOL_RE.finditer(text_str):
        if m.start() > pos:
            out.append(text_str[pos:m.start()])
        out.append_text(_render_symbol(m.group(1)))
        pos = m.end()
    if pos < len(text_str):
        out.append(text_str[pos:])
    return out


def _render_symbol(sym: str) -> Text:
    sym = sym.strip()
    # Hybrid / Phyrexian, e.g. W/U, 2/W, W/P
    if "/" in sym:
        parts = sym.split("/")
        # Color by the first colored part we recognize.
        color = "yellow"
        glyph = "".join(p for p in parts)
        for p in parts:
            if p in MANA_COLORS:
                color = MANA_COLORS[p][1]
                break
        return Text(f"({glyph})", style=color)
    if sym.isdigit() or sym in {"X", "Y", "Z"}:
        return Text(sym, style="grey85 on grey30")
    if sym in MANA_COLORS:
        glyph, color = MANA_COLORS[sym]
        return Text(glyph, style=f"bold {color}")
    # Unknown symbol - show raw.
    return Text(sym, style="grey85")


# ---------------------------------------------------------------------------
# Panel rendering
# ---------------------------------------------------------------------------


class Panel:
    """Builds a fixed-width card panel as a list of rich Text lines."""

    def __init__(self, width: int, border_style: str):
        self.width = width
        self.border = border_style
        self.lines: list[Text] = []

    def _bar(self, left: str, fill: str, right: str) -> None:
        self.lines.append(
            Text(left + fill * self.width + right, style=self.border)
        )

    def top(self) -> None:
        self._bar("╭", "─", "╮")

    def bottom(self) -> None:
        self._bar("╰", "─", "╯")

    def divider(self) -> None:
        self._bar("├", "─", "┤")

    def row(self, content: Text) -> None:
        """Pad/truncate a Text to exactly self.width cells, add borders."""
        content = content.copy()
        content.truncate(self.width, pad=True)
        row = Text("│", style=self.border)
        row.append_text(content)
        row.append("│", style=self.border)
        self.lines.append(row)

    def blank(self) -> None:
        self.row(Text(""))

    def art_row(self, ansi_line: str) -> None:
        """Embed a raw ANSI half-block art line as a bordered panel row."""
        self.row(Text.from_ansi(ansi_line))

    def text_block(self, text_str: str, style: str = "") -> None:
        """Word-wrap plain-ish text (with mana symbols) into rows."""
        for para in text_str.split("\n"):
            if not para.strip():
                self.blank()
                continue
            wrapped = textwrap.wrap(para, width=self.width) or [""]
            for wline in wrapped:
                rendered = render_mana(wline)
                if style:
                    rendered.stylize(style)
                self.row(rendered)


def _split_left_right(left: Text, right: Text, width: int) -> Text:
    """Compose a line with `left` flushed left and `right` flushed right."""
    combined = left.copy()
    gap = width - left.cell_len - right.cell_len
    if gap < 1:
        gap = 1
    combined.append(" " * gap)
    combined.append_text(right)
    return combined


def build_face_panel(
    face: dict,
    card: dict,
    width: int,
    art_lines: Optional[list[str]] = None,
) -> list[Text]:
    """Render a single card face (or whole card) into panel lines.

    If ``art_lines`` (raw ANSI half-block rows, each ``width`` cells wide) is
    given, the art is framed inside the box between the title and type line,
    like the art window on a real card.
    """
    border = frame_color(card)
    panel = Panel(width, border)

    name = face.get("name", "???")
    cost = face.get("mana_cost", "") or ""

    panel.top()

    # Name + mana cost on the top line.
    cost_text = render_mana(cost)
    name_avail = max(0, width - cost_text.cell_len - 1)
    name_text = Text(name, style="bold")
    name_text.truncate(name_avail, overflow="ellipsis")
    panel.row(_split_left_right(name_text, cost_text, width))

    # Art window inside the frame, with an artist caption.
    if art_lines:
        panel.divider()
        for line in art_lines:
            panel.art_row(line)
        artist = face.get("artist") or card.get("artist")
        if artist:
            caption = Text(f"Illus. {artist}", style="dim italic")
            caption.truncate(width, overflow="ellipsis")
            row = Text(" " * (width - caption.cell_len))
            row.append_text(caption)
            panel.row(row)

    # Type line (wrapped; long subtype lists don't fit on one line).
    type_line = face.get("type_line", "")
    if type_line:
        panel.text_block(type_line, style="italic grey85")

    panel.divider()

    # Rules / oracle text.
    oracle = face.get("oracle_text", "") or ""
    if "Planeswalker" in type_line:
        _render_planeswalker(panel, oracle)
    elif oracle:
        panel.text_block(oracle)
    else:
        panel.blank()

    # Flavor text in dim italics, separated by a divider.
    flavor = face.get("flavor_text")
    if flavor:
        panel.divider()
        panel.text_block(flavor, style="dim italic")

    panel.divider()

    # Bottom line: set/rarity on the left, P/T or loyalty on the right.
    set_code = (card.get("set") or "").upper()
    rarity = card.get("rarity", "")
    left = Text(f"{set_code}", style="grey62")
    if rarity:
        left.append(" · ")
        left.append(rarity[:1].upper(), style=RARITY_STYLE.get(rarity, "white"))

    right = Text("")
    if face.get("power") is not None and face.get("toughness") is not None:
        right = Text(f"{face['power']}/{face['toughness']}", style="bold")
    elif face.get("loyalty") is not None:
        right = Text(f"◆{face['loyalty']}", style="bold yellow")
    elif face.get("defense") is not None:
        right = Text(f"⛨{face['defense']}", style="bold")

    panel.row(_split_left_right(left, right, width))
    panel.bottom()
    return panel.lines


_PW_PREFIX_RE = re.compile(r"^([+\-−]?\d+|0|[+\-−]X):\s")


def _render_planeswalker(panel: Panel, oracle: str) -> None:
    """Render planeswalker loyalty abilities, highlighting +N/-N prefixes."""
    for line in oracle.split("\n"):
        m = _PW_PREFIX_RE.match(line)
        if m:
            prefix = m.group(1)
            rest = line[m.end():]
            color = "green" if prefix.startswith("+") else "red"
            if prefix.lstrip("+-−").isdigit() and not prefix[0] in "+-−":
                color = "yellow"
            # Wrap the remainder, indenting continuation lines.
            body = f"[{prefix}] {rest}"
            wrapped = textwrap.wrap(body, width=panel.width) or [""]
            for i, wline in enumerate(wrapped):
                rt = render_mana(wline)
                if i == 0:
                    # Style just the [prefix] token.
                    tok = f"[{prefix}]"
                    if wline.startswith(tok):
                        rt = Text(tok, style=f"bold {color}")
                        rt.append_text(render_mana(wline[len(tok):]))
                panel.row(rt)
        else:
            panel.text_block(line)


# ---------------------------------------------------------------------------
# Multi-face handling
# ---------------------------------------------------------------------------


def get_faces(card: dict) -> list[dict]:
    """Return the list of renderable faces for a card.

    Double-faced / modal cards have card_faces with their own images.
    Split / adventure cards also use card_faces but share one image.
    """
    faces = card.get("card_faces")
    if faces and len(faces) >= 2:
        return faces
    return [card]


def join_panels_side_by_side(panels: list[list[Text]]) -> list[Text]:
    """Join multiple panel column-blocks horizontally with a gutter."""
    height = max(len(p) for p in panels)
    gutter = "  "
    rows: list[Text] = []
    for i in range(height):
        row = Text()
        for j, panel in enumerate(panels):
            if j:
                row.append(gutter)
            if i < len(panel):
                row.append_text(panel[i])
            else:
                # pad with blanks matching panel width
                row.append(" " * panel[0].cell_len)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Terminal art (ANSI half-blocks)
# ---------------------------------------------------------------------------


def _download_art(face: dict, card: dict) -> Optional[Path]:
    """Download (and cache) the art_crop for a face. Returns local path."""
    uris = face.get("image_uris") or card.get("image_uris") or {}
    url = uris.get("art_crop")
    if not url:
        return None
    cache_key = f"art:{url}"
    path = _cache_path(cache_key, ".img")
    if path.exists() and time.time() - path.stat().st_mtime <= CACHE_TTL:
        return path
    try:
        raw = _http_get(url, accept="image/*")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path
    except (error.URLError, OSError):
        return None


def _rgb_escape(r: int, g: int, b: int, fg: bool) -> str:
    # Always emit truecolor; rich downgrades it to whatever the terminal
    # supports (256 / 16 colors) when the line is printed.
    layer = 38 if fg else 48
    return f"\x1b[{layer};2;{r};{g};{b}m"


def render_art(face: dict, card: dict, target_cols: int) -> Optional[list[str]]:
    """Render a face's art crop as ANSI half-block pixel art.

    Returns a list of terminal lines (each exactly ``target_cols`` cells wide
    and reset-terminated), or None if art is unavailable. Two vertical pixels
    share one character cell: the upper pixel becomes the foreground of '▀'
    and the lower pixel the background.
    """
    if not HAS_PIL:
        Console(stderr=True).print(
            "[yellow]Note:[/yellow] Pillow not installed; skipping art. "
            "Install with: pip install Pillow"
        )
        return None
    path = _download_art(face, card)
    if path is None:
        Console(stderr=True).print(
            "[yellow]Note:[/yellow] no art available for this card."
        )
        return None
    try:
        img = Image.open(path).convert("RGB")
    except Exception:  # pragma: no cover - corrupt cache
        return None

    w, h = img.size
    scale = target_cols / w
    new_w = target_cols
    new_h = max(2, int(h * scale))
    if new_h % 2:  # need an even number of rows for half-block pairing
        new_h += 1
    img = img.resize((new_w, new_h))
    px = img.load()

    lines = []
    for y in range(0, new_h, 2):
        parts = []
        for x in range(new_w):
            tr, tg, tb = px[x, y]
            br, bg, bb = px[x, y + 1]
            parts.append(
                _rgb_escape(tr, tg, tb, fg=True)
                + _rgb_escape(br, bg, bb, fg=False)
                + "▀"
            )
        parts.append("\x1b[0m")
        lines.append("".join(parts))
    return lines


# ---------------------------------------------------------------------------
# Top-level rendering
# ---------------------------------------------------------------------------


def display_card(card: dict, console: Console, show_art: bool) -> None:
    faces = get_faces(card)

    # Decide layout width. Side-by-side only if the terminal is wide enough.
    term_width = console.size.width
    multi = len(faces) >= 2
    side_by_side = multi and term_width >= (PANEL_WIDTH + 2) * len(faces) + 2

    # Split / adventure / flip cards share one image across faces: show it
    # only on the first face instead of downloading and drawing it twice.
    per_face_art = multi and all(f.get("image_uris") for f in faces)

    panels = []
    for i, face in enumerate(faces):
        # Render art at the panel's interior width so it frames inside the box.
        want_art = show_art and (i == 0 or per_face_art)
        art_lines = render_art(face, card, PANEL_WIDTH) if want_art else None
        panels.append(build_face_panel(face, card, PANEL_WIDTH, art_lines))

    _print_panels(console, panels, side_by_side=side_by_side)


def _print_panels(
    console: Console, panels: list[list[Text]], side_by_side: bool
) -> None:
    if side_by_side and len(panels) > 1:
        for row in join_panels_side_by_side(panels):
            console.print(row)
    else:
        for i, panel in enumerate(panels):
            if i:
                console.print()
            for line in panel:
                console.print(line)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mtgcard",
        description="Render Magic: The Gathering cards as terminal art.",
    )
    p.add_argument("name", nargs="*", help="card name (fuzzy matched)")
    p.add_argument("--set", dest="set_code", help="pin to a specific set code")
    p.add_argument(
        "--no-color", action="store_true", help="disable colored output"
    )
    p.add_argument(
        "--art",
        action="store_true",
        help="render the card art as terminal pixel art above the panel",
    )
    p.add_argument(
        "--random",
        action="store_true",
        help="fetch a random card instead of searching by name",
    )
    p.add_argument("--version", action="version", version=f"mtgcard {__version__}")
    return p


def _force_utf8_stdio() -> None:
    """Ensure stdout/stderr can emit box-drawing chars on legacy Windows
    consoles (cp1252) or when output is piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfig = getattr(stream, "reconfigure", None)
        if reconfig is not None:
            try:
                reconfig(encoding="utf-8")
            except (ValueError, OSError):
                pass


def main(argv: Optional[list[str]] = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    name = " ".join(args.name).strip() or None

    if not args.random and not name:
        Console(stderr=True).print(
            "[red]Error:[/red] provide a card name or use --random."
        )
        return 2

    console = Console(no_color=args.no_color, highlight=False)
    err = Console(stderr=True, highlight=False)

    # Pixel art is nothing but color: without it the art becomes a wall of
    # plain '▀' characters, so skip it when colors are off or output is piped.
    show_art = args.art
    if show_art and (
        args.no_color or not console.is_terminal or console.color_system is None
    ):
        err.print(
            "[yellow]Note:[/yellow] skipping art (needs a color terminal)."
        )
        show_art = False

    prune_cache()

    try:
        card = fetch_card(name, args.set_code, args.random)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    except MtgCardError as exc:
        err.print(f"[red]Error:[/red] {escape(str(exc))}")
        return 1
    except Exception as exc:  # pragma: no cover
        err.print(f"[red]Error:[/red] {escape(str(exc))}")
        return 1

    display_card(card, console, show_art=show_art)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
