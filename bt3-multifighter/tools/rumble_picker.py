"""Royal Rumble participants: a roster board of the entrants and a portrait grid that picks a fighter for one.

Both screens belong to the setup panel (rumble_mode.Panel, views 'participants' and 'picker'); the rules, the flow
and the saved setup stay the panel's, only the picking is drawn and steered here.

- Board: one card per entrant #01..#N: the fighter's select portrait with its costume, a Random card ('?') or a
  player's Pick in Select card (that player picks on the native Team Select); in Two teams a team colour bar under
  each card (the team run_plan gives that entrant). A detail strip shows the card under the cursor.
- Picker: the disc's roster (rumble_data.roster) as a grid of the game's own select portraits, Random and (for a
  player's entrant) Pick in Select first, a cursor, the fighter's name and costume, the fighters other entrants
  already have dimmed with that entrant's number (refused, as before), and a scroll bar. The costume choice offers
  the costumes the fighter has on the disc (costume_count): an empty costume slot never finishes loading.

Look: the setup panel's colours with the game's own art: the select portraits the mod extracted from the player's
disc (character_names, assets/portraits) and the game's resident menu font ('Fnt5PS2', the font of the main menu
descriptions, read once from guest RAM in the layout native_hud_style knows; the mod's sans font when it is not
there). The picture goes out as ONE 256-colour texture in the Ki Storm background format (a 512x448 PSMT8 upload
at loading_protocol.BG_TBP with its CLUT and one sprite) so the portraits keep their colours. No guest code changes
and no new guest memory: the packet is published in the loading cover's own buffers like every setup panel.

Pad (raw bits as team_assignment collects them; accept/back follow the disc, regional.RAW_ACCEPT / RAW_BACK):
    board   D-pad move, accept opens the picker, L1/R1 costume of a set fighter, Square resets every entrant,
            back returns to the setup rows
    picker  D-pad move (the rows scroll), L2/R2 a page of rows, L1/R1 costume, accept sets the entrant (the board
            then moves on to the next entrant), back cancels
"""
import struct
from functools import lru_cache

import rumble_data as data
from localization import tr
from native_map import JPN

# Raw pad bits (input_binding order: the word team_assignment collects).
UP, RIGHT, DOWN, LEFT = 0x10, 0x20, 0x40, 0x80
L2, R2, L1, R1 = 0x100, 0x200, 0x400, 0x800
SQUARE = 0x8000

# ---------------------------------------------------------------- texts
BOARD_TITLE = 'PARTICIPANTS'
PICKER_TITLE = 'ENTRANT #{slot:02d}'
ENTRANTS_CHIP = '{n} ENTRANTS'
TEAM_CHIP = 'TEAM {n}'
TEAM_LABEL = 'Team {n}'
CPU_LABEL = 'CPU'
PLAYER_BADGE = 'P{n}'
PICK_IN_SELECT = 'Pick in Select'
PICK_TILE = 'PICKS'
RANDOM_LABEL = 'Random'
COSTUME = 'Costume {n}'
SUMMARY = '{fixed} set / {rand} Random'
SUMMARY_PICKS = '{n} pick in Select'
CURRENT = 'Now: {name}'
USED_BY = 'Already entrant #{slot:02d} - choose another fighter.'
NOTE_PICK = 'Player {n} picks this fighter on the Team Select.'
NOTE_RANDOM = 'A fighter is drawn at random when the rumble starts.'
NOTE_SET = 'Enters the rumble as entrant #{slot:02d}.'
NO_COSTUME = 'This fighter has no costume {n} on the disc: L1/R1 to change it.'
FOOTER_BOARD_USA = 'D-pad move · Cross choose · L1/R1 costume · Square reset all · Triangle back'
FOOTER_BOARD_JPN = 'D-pad move · Circle choose · L1/R1 costume · Square reset all · Cross back'
FOOTER_BOARD = FOOTER_BOARD_JPN if JPN else FOOTER_BOARD_USA
FOOTER_PICK_USA = 'D-pad move · L2/R2 page · L1/R1 costume · Cross set · Triangle cancel'
FOOTER_PICK_JPN = 'D-pad move · L2/R2 page · L1/R1 costume · Circle set · Cross cancel'
FOOTER_PICK = FOOTER_PICK_JPN if JPN else FOOTER_PICK_USA
TEXTS = (BOARD_TITLE, PICKER_TITLE, ENTRANTS_CHIP, TEAM_CHIP, TEAM_LABEL, PICK_IN_SELECT, PICK_TILE, RANDOM_LABEL,
         COSTUME, SUMMARY, SUMMARY_PICKS, CURRENT, USED_BY, NOTE_PICK, NOTE_RANDOM, NOTE_SET, NO_COSTUME,
         FOOTER_BOARD_USA, FOOTER_BOARD_JPN, FOOTER_PICK_USA, FOOTER_PICK_JPN)

# ---------------------------------------------------------------- colours (the setup panel's, team_assignment)
BG, PANEL, EDGE = (10, 16, 28), (31, 46, 66), (64, 80, 102)
GOLD, WHITE, DIM, TEXT = (249, 197, 90), (242, 244, 249), (150, 162, 182), (203, 216, 234)
BLUE, RED, BAR = (71, 184, 241), (240, 104, 92), (245, 184, 63)
TEAM_RGB = ((72, 188, 255), (255, 120, 72))            # battle_mode_policy.TEAM_RGB of Team 1 / Team 2
CARD = (20, 30, 46)
OUTLINE = (6, 9, 16)
GLOW = (120, 86, 24)
GOLD_TOP, GOLD_DEEP = (255, 236, 160), (236, 150, 36)

# ---------------------------------------------------------------- layout (512 x 448 menu frame)
W, H = 512, 448
RULE_Y = 38                     # the line under the header
SUB_Y = 44                      # the summary line
GRID_TOP = 64
DETAIL_Y, DETAIL_H = 324, 82    # the detail strip (both views)
FOOTER_Y = 412
GRID_BOTTOM = DETAIL_Y - 8
PICK_COLS, PICK_ROWS, PICK_CELL, PICK_STEP = 9, 5, 48, 52
PICK_X0 = 20

# ---------------------------------------------------------------- costumes the disc has
# BT3: the costume slots with a model, character 0..160. Read from the discs' model packages (USA global file
# 1424 + 10 * character + costume; the European and Japanese discs agree): 141 characters have 2, 13 have 3, 7 have 4.
# An empty slot is a 64-byte stub, and a match whose entrant wears one never finishes loading.
BT3_COSTUMES = ('4443333222222433322222222432244222222222222222222222222233222222223322222222222222222222222222222222'
                '2232222222222222222222222222222222222222222222222222222222222')


def costume_count(character):
    """How many costumes `character` can wear in the rumble: BT3 from BT3_COSTUMES, BT4 from the scanned ISO profile
    (bt4_resources), both at most the 4 a saved participant keeps (rumble_data.validate: costume 0..3); 4 (every
    slot, as the picker always offered) when that is unknown."""
    if data.family() == 'bt4':
        try:
            import bt4_resources
            return max(1, min(4, bt4_resources.costume_count(character)))
        except Exception:   # noqa: BLE001 - no profile yet: the picker's previous four
            return 4
    if type(character) is int and 0 <= character < len(BT3_COSTUMES):
        return int(BT3_COSTUMES[character])
    return 4


def effective_costume(character, costume):
    """The costume a choice gives `character`: the chosen one, or its last costume when it has fewer."""
    return max(0, min(costume, costume_count(character) - 1))


# ---------------------------------------------------------------- the game's resident font
FONT_MAGIC = b'5tnF 2SP'
CELL = 20                       # glyph cell (px); capitals cover rows 5..17
CAP_TOP, CAP_ROWS = 5, 13
# Where the font header sits once the main menu is up (rig savestates, Dec 9): BT3 USA, BT4, BT3 Europe, BT3 Japan.
# Anywhere else: the sans font draws.
KNOWN_FONTS = (0x530840, 0x549C00, 0x52E3C0, 0x5FCA40)
_FONT = {}


class _GuestRam:
    """Slices of guest RAM through a PINE client (what native_hud_style.font_planes reads)."""

    def __init__(self, client):
        self.client = client

    def __len__(self):
        return 0x2000000

    def __getitem__(self, item):
        if isinstance(item, slice):
            return self.client.read(item.start, item.stop - item.start)
        return self.client.read(item, 1)[0]


def font_at(ram, pos):
    """The resident font whose 'Fnt5PS2' header is at pos (native_hud_style.find_font's checks), or None."""
    if bytes(ram[pos:pos + 8]) != FONT_MAGIC:
        return None
    head = bytes(ram[pos:pos + 0x24])
    desc, table, count, cw, ch = (struct.unpack_from('<I', head, off)[0] for off in (12, 20, 24, 28, 32))
    if not (0x100000 <= desc < len(ram) - 64 and 0x100000 <= table < len(ram) - 6 * count and 0 < count < 4096
            and (cw, ch) == (CELL, CELL)):
        return None
    raw = bytes(ram[table:table + 6 * count])
    glyphs = {}
    for i in range(count):
        e = raw[6 * i:6 * i + 6]
        glyphs[e[0] | e[1] << 8] = (e[2] | (e[3] & 3) << 8, e[4], (e[3] >> 2) & 31, e[3] >> 7)
    if sum(c in glyphs for c in range(0x41, 0x5B)) + sum(c in glyphs for c in range(0x61, 0x7B)) < 52:
        return None
    return dict(header=pos, descriptor=desc, glyphs=glyphs, cell=(CELL, CELL))


class GameFont:
    """Glyph masks of the resident font (2-bit anti-aliased levels), drawn at any cell size."""

    def __init__(self, glyphs, width, height, indices):
        self.glyphs, self.width, self.height, self.indices = glyphs, width, height, bytes(indices)
        self._masks = {}
        self._lines = {}

    @classmethod
    def from_ram(cls, ram, positions=KNOWN_FONTS):
        import native_hud_style as nhs
        for pos in positions:
            font = font_at(ram, pos)
            if font is not None:
                width, height, indices = nhs.font_planes(ram, font)
                return cls(font['glyphs'], width, height, indices)
        return None

    def covers(self, text):
        return all(ord(c) in self.glyphs for c in text)

    def _glyph(self, code):
        mask = self._masks.get(code)
        if mask is None:
            from PIL import Image
            gx, gy, w, plane = self.glyphs[code]
            w = max(1, w)
            out = bytearray(w * CELL)
            for row in range(CELL):
                for col in range(w):
                    sx, sy = gx + col, gy + row
                    if sx < self.width and sy < self.height:
                        v = self.indices[sy * self.width + sx]
                        out[row * w + col] = (0, 96, 176, 255)[(v >> 2) & 3 if plane else v & 3]
            mask = self._masks[code] = Image.frombytes('L', (w, CELL), bytes(out))
        return mask

    def advance(self, text):
        return sum(self.glyphs[ord(c)][2] for c in text)

    def line(self, text, cell):
        """'L' mask of one line at `cell` px per glyph cell."""
        key = (text, cell)
        mask = self._lines.get(key)
        if mask is not None:
            return mask
        from PIL import Image
        width = max(1, self.advance(text))
        mask = Image.new('L', (width, CELL), 0)
        x = 0
        for c in text:
            mask.paste(self._glyph(ord(c)), (x, 0))
            x += self.glyphs[ord(c)][2]
        if cell != CELL:
            mask = mask.resize((max(1, round(width * cell / CELL)), max(1, cell)), Image.Resampling.LANCZOS)
        if len(self._lines) > 600:
            self._lines.clear()
        self._lines[key] = mask
        return mask


def game_font(client=None, retry=False):
    """The resident game font (kept once found), or None: then the sans font draws. Reads through `client`."""
    font = _FONT.get('font')
    if font is not None or client is None or (_FONT.get('missing') and not retry):
        return font
    try:
        font = GameFont.from_ram(_GuestRam(client))
    except Exception:   # noqa: BLE001 - a font problem only costs the look, never the panel
        font = None
    if font is None:
        _FONT['missing'] = True
    else:
        _FONT['font'] = font
    return font


# ---------------------------------------------------------------- lettering
def _fold(text, font):
    """`text` as the game font can draw it: as is, or with the accents folded away when the font lacks them (the
    Japanese font has the ASCII letters only, as regional.NATIVE_FONT_ASCII says)."""
    if font.covers(text):
        return text
    import unicodedata
    folded = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return folded.replace('\u00b7', '-')


@lru_cache(maxsize=64)
def _sans(size):
    import fonts
    return fonts.truetype('sans-bold', size)


class Ink:
    """Text on the picture: the game font when it has every glyph, else the mod's sans font (fonts.py)."""

    def __init__(self, image, font=None):
        from PIL import ImageDraw
        self.im, self.font = image, font
        self.d = ImageDraw.Draw(image)

    def _game(self, text, game):
        return game and self.font is not None and self.font.covers(_fold(text, self.font))

    def width(self, text, cell, game=True):
        if self._game(text, game):
            return max(1, round(self.font.advance(_fold(text, self.font)) * cell / CELL))
        return round(self.d.textlength(text, font=_sans(max(7, round(cell * 0.8)))))

    def fit(self, text, cell, limit, game=True, smallest=9):
        """The largest cell <= `cell` at which `text` is at most `limit` px wide (down to `smallest`)."""
        while cell > smallest and self.width(text, cell, game) > limit:
            cell -= 1
        return cell

    def text(self, x, y, text, cell=CELL, fill=WHITE, outline=OUTLINE, game=True, align='left', gradient=None,
             limit=None):
        """Capitals' top of `text` at y; align 'left' / 'center' / 'right' around x; gradient = (top, bottom);
        limit = shrink until it is at most that wide. Returns the drawn width."""
        from PIL import Image, ImageDraw, ImageFilter
        if not text:
            return 0
        if limit:
            cell = self.fit(text, cell, limit, game)
        if self._game(text, game):
            mask = self.font.line(_fold(text, self.font), cell)
            top = y - round(CAP_TOP * cell / CELL)
        else:
            f = _sans(max(7, round(cell * 0.8)))
            left_, top_, right_, bottom_ = self.d.textbbox((0, 0), text, font=f, anchor='ls')
            cap = -self.d.textbbox((0, 0), 'H', font=f, anchor='ls')[1]
            mask = Image.new('L', (right_ - left_ + 2, bottom_ - top_ + 2), 0)
            ImageDraw.Draw(mask).text((1 - left_, 1 - top_), text, font=f, fill=255, anchor='ls')
            top = y - (1 - top_) + cap
        w = mask.size[0]
        left = x if align == 'left' else x - w // 2 if align == 'center' else x - w
        if outline is not None:
            self.im.paste(outline, (left, top), mask.filter(ImageFilter.MaxFilter(3)))
        if gradient:
            a, b = gradient
            span = max(1, mask.size[1] - 1)
            column = Image.new('RGB', (1, mask.size[1]))
            column.putdata([tuple(round(a[i] + (b[i] - a[i]) * yy / span) for i in range(3))
                            for yy in range(mask.size[1])])
            self.im.paste(column.resize(mask.size), (left, top), mask)
        else:
            self.im.paste(fill, (left, top), mask)
        return w


_T = {'settings': None}


def _t(text, **values):
    return tr(text, _T['settings'], **values)


# ---------------------------------------------------------------- portraits and tiles
@lru_cache(maxsize=512)
def portrait(character, size):
    """The disc's select portrait of `character` at size x size (RGBA), or None."""
    from PIL import Image
    try:
        from character_names import character_info
        info = character_info(character)
        path = info.get('portrait_path') or info.get('bitmap_path')
        if not path:
            return None
        with Image.open(path) as source:
            pic = source.convert('RGBA')
        return pic if pic.size == (size, size) else pic.resize((size, size), Image.Resampling.LANCZOS)
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _fighter_tile(ink, x, y, size, character, name):
    """The fighter's portrait, or the initial on a dark tile when the disc has no portrait for it."""
    ink.d.rectangle((x, y, x + size - 1, y + size - 1), fill=CARD)
    pic = portrait(character, size)
    if pic is not None:
        ink.im.paste(pic, (x, y), pic)
    else:
        ink.text(x + size // 2, y + size // 2 - 8, (name or '?')[:1].upper(), cell=24, fill=DIM, align='center')


def _random_tile(ink, x, y, size, label=True):
    d = ink.d
    d.rectangle((x, y, x + size - 1, y + size - 1), fill=(24, 30, 52))
    for k in range(-size, size, 6):                     # a faint diagonal weave
        d.line((x + max(0, k), y + max(0, -k), x + min(size - 1, size - 1 + k), y + min(size - 1, size - 1 - k)),
               fill=(31, 40, 68))
    q = max(18, size * 11 // 20)
    lift = 5 if (label and size >= 44) else 0
    ink.text(x + size // 2, y + (size - round(CAP_ROWS * q / CELL)) // 2 - lift, '?', cell=q,
             gradient=(GOLD_TOP, GOLD_DEEP), align='center')
    if label and size >= 44:
        ink.text(x + size // 2, y + size - 12, _t(RANDOM_LABEL).upper(), cell=11, fill=TEXT, align='center',
                 limit=size - 4)


def _pick_tile(ink, x, y, size, player, label=True):
    d = ink.d
    top, bottom = (44, 98, 150), (16, 36, 66)
    for k in range(size):
        d.line((x, y + k, x + size - 1, y + k),
               fill=tuple(round(a + (b - a) * k / max(1, size - 1)) for a, b in zip(top, bottom)))
    q = max(16, size * 9 // 20)
    lift = 5 if (label and size >= 44) else 0
    ink.text(x + size // 2, y + (size - round(CAP_ROWS * q / CELL)) // 2 - lift, PLAYER_BADGE.format(n=player),
             cell=q, gradient=((226, 246, 255), BLUE), align='center')
    if label and size >= 44:
        ink.text(x + size // 2, y + size - 12, _t(PICK_TILE), cell=11, fill=TEXT, align='center', limit=size - 4)


def _frame(d, x, y, size, selected, colour=None):
    if selected:
        d.rectangle((x - 4, y - 4, x + size + 3, y + size + 3), fill=GLOW)
    d.rectangle((x - 2, y - 2, x + size + 1, y + size + 1), fill=GOLD if selected else (colour or EDGE))


def _pip_step(count, size):
    return size + (3 if count <= 5 else 1)


def _pips(d, right, y, costume, count, size=5):
    """One pip per costume the fighter has, right-aligned at `right`, the chosen one gold (none past the last)."""
    step = _pip_step(count, size)
    x = right - count * step + (step - size)
    for i in range(count):
        d.rectangle((x + i * step, y, x + i * step + size - 1, y + size - 1),
                    fill=GOLD if i == costume else (90, 104, 128), outline=OUTLINE)


# ---------------------------------------------------------------- what an entrant is
def entrant_teams(rules, humans):
    """The team (0 / 1) run_plan gives each entrant index in Two teams; None in a free-for-all."""
    if rules['variant'] != 'teams':
        return None
    n = rules['entrants']
    player_teams = list(rules.get('player_teams') or [0, 0, 0, 0])[:4]
    if humans == 0:
        teams, counts_ = [0], [1, 0]
    else:
        teams = [player_teams[k] & 1 for k in range(humans)]
        counts_ = [teams.count(0), teams.count(1)]
    while len(teams) < n:
        team = 1 if counts_[0] >= counts_[1] else 0
        counts_[team] += 1
        teams.append(team)
    return teams[:n]


def entrant_kind(rules, humans, k):
    """('pick', player) / ('random', player or None) / ('fighter', (character, costume))."""
    parts = rules.get('participants') or []
    cur = parts[k] if k < len(parts) else None
    human = k + 1 if k < humans else None
    if isinstance(cur, dict):
        return 'fighter', (cur['character'], cur.get('costume', 0))
    if cur is None and human:
        return 'pick', human
    return 'random', human


def used_by(rules, k):
    """{character: entrant index} of the fighters the other entrants already have."""
    parts = rules.get('participants') or []
    return {parts[j]['character']: j for j in range(min(rules['entrants'], len(parts)))
            if j != k and isinstance(parts[j], dict)}


def counts(rules, humans):
    """(fixed fighters, random, Pick in Select) among the entrants."""
    kinds = [entrant_kind(rules, humans, k)[0] for k in range(rules['entrants'])]
    return kinds.count('fighter'), kinds.count('random'), kinds.count('pick')


# ---------------------------------------------------------------- frame parts
def _header(ink, title, chips):
    d = ink.d
    d.rectangle((0, 0, W - 1, 4), fill=BAR)
    x = W - 16
    for text, colour, fill in reversed(chips):
        w = ink.width(text, 13) + 18
        d.rounded_rectangle((x - w, 12, x, 30), radius=9, fill=fill)
        ink.text(x - w // 2, 17, text, cell=13, fill=colour, outline=None, align='center')
        x -= w + 6
    ink.text(18, 12, title, cell=24, gradient=(GOLD_TOP, GOLD_DEEP), limit=x - 26)
    d.line((14, RULE_Y, W - 15, RULE_Y), fill=EDGE)


def _footer(ink, text):
    d = ink.d
    d.rectangle((0, FOOTER_Y, W - 1, H - 1), fill=PANEL)
    d.line((0, FOOTER_Y, W - 1, FOOTER_Y), fill=EDGE)
    ink.text(W // 2, FOOTER_Y + 13, text, cell=14, fill=TEXT, outline=None, align='center', limit=W - 24)


def _chip(ink, x, y, text, colour, fill=BG):
    w = ink.width(text, 13) + 16
    ink.d.rounded_rectangle((x, y, x + w, y + 18), radius=8, fill=fill, outline=colour)
    ink.text(x + w // 2, y + 5, text, cell=13, fill=colour, outline=None, align='center')
    return w


def _detail(ink, kind, value, k, humans, teams, note=None, note_colour=GOLD):
    """The strip under the grid: big portrait, name, entrant number, role, team, costume and a line."""
    d = ink.d
    y0 = DETAIL_Y
    d.rounded_rectangle((14, y0, W - 15, y0 + DETAIL_H), radius=7, fill=PANEL, outline=EDGE)
    px, py = 24, y0 + 9
    d.rectangle((px - 2, py - 2, px + 65, py + 65), fill=GOLD)
    if kind == 'fighter':
        character, costume = value
        name = data.names().get(character) or f'Fighter {character}'
        _fighter_tile(ink, px, py, 64, character, name)
    elif kind == 'pick':
        _pick_tile(ink, px, py, 64, value)
        name = _t(PICK_IN_SELECT)
    else:
        _random_tile(ink, px, py, 64)
        name = _t(RANDOM_LABEL)
    tx = px + 80
    ink.text(tx, y0 + 11, name, cell=22, fill=WHITE, limit=W - 30 - tx)
    x = tx
    x += _chip(ink, x, y0 + 35, f'#{k + 1:02d}', GOLD) + 6
    x += _chip(ink, x, y0 + 35, PLAYER_BADGE.format(n=k + 1) if k < humans else CPU_LABEL,
               BLUE if k < humans else DIM) + 6
    if teams is not None:
        x += _chip(ink, x, y0 + 35, _t(TEAM_LABEL, n=teams[k] + 1), TEAM_RGB[teams[k]]) + 6
    if kind == 'fighter':
        count = costume_count(value[0])
        missing = value[1] >= count
        label = _t(COSTUME, n=value[1] + 1)
        colour = RED if missing else GOLD
        w = ink.width(label, 13) + 24 + count * _pip_step(count, 5)
        d.rounded_rectangle((x, y0 + 35, x + w, y0 + 53), radius=8, fill=BG, outline=colour)
        ink.text(x + 9, y0 + 40, label, cell=13, fill=colour, outline=None)
        _pips(d, x + w - 9, y0 + 42, value[1], count)
        if missing and note is None:
            note, note_colour = _t(NO_COSTUME, n=value[1] + 1), RED
    if note is None:
        note = (_t(NOTE_PICK, n=value) if kind == 'pick' else _t(NOTE_RANDOM) if kind == 'random'
                else _t(NOTE_SET, slot=k + 1))
    ink.text(tx, y0 + 62, note, cell=14, fill=note_colour, outline=None, limit=W - 30 - tx)


# ---------------------------------------------------------------- board
def board_layout(n):
    """(columns, rows, card size, gap) of the entrant cards: the largest cards that fit."""
    for size in (64, 60, 56, 52, 48, 44):
        gap = 8 if size >= 56 else 6
        cols_max = (W - 32 + gap) // (size + gap)
        rows = -(-n // cols_max)
        cols = -(-n // rows)
        if rows * size + (rows - 1) * (gap + 6) <= GRID_BOTTOM - GRID_TOP - 6:
            return cols, rows, size, gap
    return 10, 3, 40, 6


def board_card_box(n, k):
    cols, rows, size, gap = board_layout(n)
    r, c = divmod(k, cols)
    in_row = min(cols, n - r * cols)
    x0 = (W - (in_row * size + (in_row - 1) * gap)) // 2
    height = rows * size + (rows - 1) * (gap + 6)
    top = GRID_TOP + 2 + (GRID_BOTTOM - GRID_TOP - 6 - height) // 2
    return x0 + c * (size + gap), top + r * (size + gap + 6), size


def board_picture(rules, humans, cursor, settings=None, font=None, variant=''):
    """The roster board: every entrant's card, the cursor's in gold, and its detail strip."""
    from PIL import Image
    _T['settings'] = settings
    im = Image.new('RGB', (W, H), BG)
    ink = Ink(im, font)
    d = ink.d
    n = rules['entrants']
    cursor = max(0, min(cursor, n - 1))
    teams = entrant_teams(rules, humans)
    fixed, rand, picks = counts(rules, humans)
    _header(ink, _t(BOARD_TITLE), [(variant.upper(), BG, GOLD), (_t(ENTRANTS_CHIP, n=n), WHITE, EDGE)])
    summary = _t(SUMMARY, fixed=fixed, rand=rand)
    if picks:
        summary += '  ·  ' + _t(SUMMARY_PICKS, n=picks)
    ink.text(18, SUB_Y, summary, cell=13, fill=TEXT, outline=None, limit=W - 36)
    for k in range(n):
        x, y, size = board_card_box(n, k)
        kind, value = entrant_kind(rules, humans, k)
        sel = k == cursor
        _frame(d, x, y, size, sel)
        if kind == 'fighter':
            _fighter_tile(ink, x, y, size, value[0], data.names().get(value[0]))
            _pips(d, x + size - 4, y + size - 8, value[1], costume_count(value[0]), size=4)
            if k < humans:                                  # a player's entrant with a set fighter
                ink.text(x + 3, y + size - 12, PLAYER_BADGE.format(n=k + 1), cell=12, fill=BLUE)
        elif kind == 'pick':
            _pick_tile(ink, x, y, size, value, label=size >= 56)
        else:
            _random_tile(ink, x, y, size, label=False)
            if value:
                ink.text(x + size - 3, y + size - 12, PLAYER_BADGE.format(n=value), cell=12, fill=BLUE, align='right')
        d.rectangle((x - 2, y - 2, x + 19, y + 11), fill=GOLD if sel else BG)
        ink.text(x + 9, y + 1, f'{k + 1:02d}', cell=12, fill=BG if sel else WHITE, outline=None, align='center')
        if teams is not None:
            d.rectangle((x - 2, y + size + 3, x + size + 1, y + size + 6), fill=TEAM_RGB[teams[k]])
    kind, value = entrant_kind(rules, humans, cursor)
    _detail(ink, kind, value, cursor, humans, teams)
    _footer(ink, _t(FOOTER_BOARD))
    return im


# ---------------------------------------------------------------- picker
def picker_items(rules, humans, k, settings=None):
    """[(key, label)]: Pick in Select (a player's entrant), Random, then the roster (rumble_data.roster)."""
    items = []
    if k < humans:
        items.append(('pick', tr(PICK_IN_SELECT, settings)))
    items.append(('random', tr(RANDOM_LABEL, settings)))
    items += [(cid, name) for cid, name in data.roster()]
    return items


def picker_rows(items):
    return -(-len(items) // PICK_COLS)


def scroll_for(cursor, top, rows=None):
    """The first visible row that keeps the cursor's row on screen."""
    row = cursor // PICK_COLS
    if row < top:
        top = row
    elif row >= top + PICK_ROWS:
        top = row - PICK_ROWS + 1
    if rows is not None:
        top = min(top, rows - PICK_ROWS)
    return max(0, top)


def picker_cell_box(index, top):
    r, c = divmod(index, PICK_COLS)
    return PICK_X0 + c * PICK_STEP, GRID_TOP + (r - top) * PICK_STEP


def picker_picture(rules, humans, k, items, cursor, costume, top, settings=None, font=None):
    """The portrait grid for entrant k: the cursor's cell in gold, the entrant's current choice in blue, fighters
    of other entrants dimmed with their number; the detail strip shows the cursor's choice."""
    from PIL import Image
    _T['settings'] = settings
    im = Image.new('RGB', (W, H), BG)
    ink = Ink(im, font)
    d = ink.d
    teams = entrant_teams(rules, humans)
    used = used_by(rules, k)
    current = entrant_kind(rules, humans, k)
    chips = [(PLAYER_BADGE.format(n=k + 1) if k < humans else CPU_LABEL, WHITE, BLUE if k < humans else EDGE)]
    if teams is not None:
        chips.append((_t(TEAM_CHIP, n=teams[k] + 1), BG, TEAM_RGB[teams[k]]))
    chips.append((f'{cursor + 1}/{len(items)}', TEXT, PANEL))
    _header(ink, _t(PICKER_TITLE, slot=k + 1), chips)
    if current[0] == 'fighter':
        now = (data.names().get(current[1][0]) or f'Fighter {current[1][0]}') + \
              '  (' + _t(COSTUME, n=current[1][1] + 1) + ')'
    else:
        now = _t(PICK_IN_SELECT if current[0] == 'pick' else RANDOM_LABEL)
    ink.text(18, SUB_Y, _t(CURRENT, name=now), cell=13, fill=TEXT, outline=None, limit=W - 36)
    mine = current[1][0] if current[0] == 'fighter' else current[0]
    for index in range(top * PICK_COLS, min(len(items), (top + PICK_ROWS) * PICK_COLS)):
        key, label = items[index]
        x, y = picker_cell_box(index, top)
        _frame(d, x, y, PICK_CELL, index == cursor, BLUE if key == mine else None)
        if key == 'random':
            _random_tile(ink, x, y, PICK_CELL)
        elif key == 'pick':
            _pick_tile(ink, x, y, PICK_CELL, k + 1)
        else:
            _fighter_tile(ink, x, y, PICK_CELL, key, label)
            if key in used:
                shade = Image.new('RGBA', (PICK_CELL, PICK_CELL), (6, 10, 18, 178))
                im.paste(shade, (x, y), shade)
                ink.text(x + PICK_CELL // 2, y + PICK_CELL // 2 - 5, f'#{used[key] + 1:02d}', cell=15, fill=GOLD,
                         align='center')
    rows = picker_rows(items)
    if rows > PICK_ROWS:
        bx = W - 17
        span = PICK_ROWS * PICK_STEP - (PICK_STEP - PICK_CELL)
        d.rounded_rectangle((bx, GRID_TOP, bx + 5, GRID_TOP + span), radius=2, fill=PANEL)
        h = max(16, span * PICK_ROWS // rows)
        y = GRID_TOP + (span - h) * top // max(1, rows - PICK_ROWS)
        d.rounded_rectangle((bx, y, bx + 5, y + h), radius=2, fill=GOLD)
    key = items[cursor][0] if items else 'random'
    note, colour = None, GOLD
    if key == 'pick':
        kind, value = 'pick', k + 1
    elif key == 'random':
        kind, value = 'random', (k + 1 if k < humans else None)
    else:
        kind, value = 'fighter', (key, effective_costume(key, costume))
        if key in used:
            note, colour = _t(USED_BY, slot=used[key] + 1), RED
    _detail(ink, kind, value, k, humans, teams, note=note, note_colour=colour)
    _footer(ink, _t(FOOTER_PICK))
    return im


# ---------------------------------------------------------------- steering
def board_input(panel, buttons):
    """Board keys on the panel's state (rumble_mode.Panel). Returns 'open', 'back' or None."""
    from regional import RAW_ACCEPT, RAW_BACK
    rules = panel.rules
    n = rules['entrants']
    cols = board_layout(n)[0]
    k = max(0, min(panel.part_idx, n - 1))
    if buttons & RAW_BACK:
        return 'back'
    if buttons & LEFT:
        k = (k - 1) % n
    if buttons & RIGHT:
        k = (k + 1) % n
    if buttons & UP and k >= cols:
        k -= cols
    if buttons & DOWN:
        if k + cols < n:
            k += cols
        elif k // cols < (n - 1) // cols:
            k = n - 1
    panel.part_idx = k
    if buttons & (L1 | R1):
        cur = rules['participants'][k]
        if isinstance(cur, dict):
            count = costume_count(cur['character'])
            cur['costume'] = (min(cur.get('costume', 0), count) + (1 if buttons & R1 else -1)) % count
    if buttons & SQUARE:
        rules['participants'] = [None] * data.ENTRANTS[1]
    if buttons & RAW_ACCEPT:
        return 'open'
    return None


def open_picker(panel):
    """Picker state for the board's entrant: the items, the cursor on the entrant's fighter (an entrant without one
    starts next to the last fighter set, so a long field is quick to fill), its costume, the scroll."""
    rules, k = panel.rules, panel.part_idx
    items = panel.picker_items = picker_items(rules, panel.humans, k, panel.settings)
    kind, value = entrant_kind(rules, panel.humans, k)
    keys = [key for key, _ in items]
    panel.picker_costume = value[1] if kind == 'fighter' else 0
    if kind == 'fighter' and value[0] in keys:
        cursor = keys.index(value[0])
    else:
        last = getattr(panel, 'picker_last', None)
        cursor = keys.index(kind) if kind in keys else 0
        if last in keys:
            cursor = min(len(keys) - 1, keys.index(last) + 1)
    panel.picker_cursor = cursor
    panel.picker_top = scroll_for(cursor, cursor // PICK_COLS - PICK_ROWS // 2, picker_rows(items))


def picker_input(panel, buttons):
    """Picker keys. Returns 'set' (the entrant is written into the rules), 'back' or None."""
    from regional import RAW_ACCEPT, RAW_BACK
    items = panel.picker_items
    if buttons & RAW_BACK:
        return 'back'
    if not items:
        return None
    total, rows = len(items), picker_rows(items)
    c = panel.picker_cursor
    top = getattr(panel, 'picker_top', 0)
    if buttons & LEFT:
        c = (c - 1) % total
    if buttons & RIGHT:
        c = (c + 1) % total
    if buttons & UP and c >= PICK_COLS:
        c -= PICK_COLS
    if buttons & DOWN:
        if c + PICK_COLS < total:
            c += PICK_COLS
        elif c // PICK_COLS < rows - 1:
            c = total - 1
    if buttons & (L2 | R2):
        sign = 1 if buttons & R2 else -1
        c = max(0, min(total - 1, c + sign * PICK_COLS * PICK_ROWS))
        top = max(0, min(rows - PICK_ROWS, top + sign * PICK_ROWS))
    if buttons & (L1 | R1) and isinstance(items[c][0], int):
        key = items[c][0]
        step = 1 if buttons & R1 else -1
        panel.picker_costume = (effective_costume(key, panel.picker_costume) + step) % costume_count(key)
    panel.picker_cursor = c
    panel.picker_top = scroll_for(c, top, rows)
    if buttons & RAW_ACCEPT:
        key = items[c][0]
        k = panel.part_idx
        if isinstance(key, int) and key in used_by(panel.rules, k):
            return None                                 # one fighter per entrant, as the picker always had it
        if key == 'pick':
            panel.rules['participants'][k] = None
        elif key == 'random':
            panel.rules['participants'][k] = 'random'
        else:
            panel.rules['participants'][k] = dict(character=key, costume=effective_costume(key, panel.picker_costume))
            panel.picker_last = key
        return 'set'
    return None


# ---------------------------------------------------------------- the texture
def texture_packet(image):
    """ONE GIF packet: the menu setup, the picture as a 512x448 PSMT8 upload at loading_protocol.BG_TBP with its
    256-colour CLUT, TEXFLUSH and one decal sprite over the frame (EOP): loading_protocol.packet_a's background."""
    from PIL import Image
    import loading_protocol as protocol
    import loading_texture_probe as gs
    pic = image.convert('RGB').quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    flat = list(pic.getpalette() or [])[:768]
    flat += [0] * (768 - len(flat))
    colours = [(flat[i], flat[i + 1], flat[i + 2], 255) for i in range(0, 768, 3)]
    out = bytearray(gs.ad_block(protocol.SETUP))
    out += gs.upload_image(protocol.BG_TBP, 8, gs.PSMT8, W, H, pic.tobytes())
    out += gs.upload_image(protocol.BG_CBP, 1, gs.PSMCT32, 16, 16, gs.clut_image(colours))
    out += gs.ad_block([(0, gs.TEXFLUSH)])
    out += gs.ad_block([(protocol.BG_TEX0, gs.TEX0_1), (protocol.NEAREST_TEX1, gs.TEX1_1),
                        (protocol.REGION_CLAMP, gs.CLAMP_1), (protocol.BG_SPRITE, gs.PRIM)])
    out += gs.textured_sprite(0, 0, W, H, 0, 0, W * 16, H * 16, eop=True)
    if len(out) % 16 or len(out) > min(protocol.PACKET_LIMIT, protocol.CAPACITY - 64):
        raise ValueError('Participants picture packet size')
    return bytes(out)


def decoded(packet):
    """The picture a texture packet shows (its indices through its CLUT): what the GS draws (tests, previews)."""
    from PIL import Image
    import loading_texture_probe as gs
    pixels_at = 16 + 9 * 16 + 80 + 16
    clut_at = pixels_at + W * H + 80 + 16
    raw = packet[clut_at:clut_at + 1024]
    palette = []
    for i in range(256):
        p = 4 * gs.clut_position(i)
        palette += list(raw[p:p + 3])
    pic = Image.frombytes('P', (W, H), bytes(packet[pixels_at:pixels_at + W * H]))
    pic.putpalette(palette)
    return pic.convert('RGB')


def publish(screen, image, client=None):
    """Show `image` on the loading cover's menu surface as one texture: GuestLoadingScreen.show_picture's steps with
    this packet in place of the rectangle packet."""
    import guest_loading_screen as gls
    packet = texture_packet(image)
    with screen.lock:
        screen.surface = gls.SURFACES['menu']
        screen._publish((packet, b'', b''))
        screen.key = None
        screen.layers = None
        return screen._show(client)
