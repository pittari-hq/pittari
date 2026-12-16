"""Lists for the terminal, moved through with the arrow keys.

The checklist: space to tick, enter to accept and again to confirm. The menu: enter picks one row.

`Checklist` holds the state and knows nothing about terminals, so it can be tested
by handing it keys. `choose` runs it on a real terminal, and falls back to typed
numbers where single key presses cannot be read.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from typing import Callable

from rich.cells import cell_len
from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.table import Table
from rich.text import Text

UP, DOWN, PAGE_UP, PAGE_DOWN, HOME, END = "up", "down", "page_up", "page_down", "home", "end"
ENTER, SPACE, ESCAPE = "enter", "space", "escape"

# Enter on the list opens a question. Unanswered for this long, it goes back to the list.
CONFIRM_SECONDS = 10.0
# Enters closer together than this are one press: a double tap or a held key can't skip the question.
SAME_PRESS_SECONDS = 0.5

# The table, in characters: the cursor and tick, the space between columns, and how wide a column may be.
MARK, GAP = 3, 2
MIN_COLUMN, MAX_COLUMN = 11, 40


@dataclass
class Item:
    id: str
    cells: tuple[str, ...]  # one per column; the first is the name
    checked: bool = True


class Checklist:
    def __init__(
        self,
        items: list[Item],
        rows: int = 12,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.items = items
        self.clock = clock
        self.confirm_by: float | None = None  # when the question goes away, or None while the list is showing
        self.last_enter = float("-inf")
        self.rows = max(3, rows)
        self.cursor = 0
        self.top = 0
        self.warning = ""

    @property
    def chosen(self) -> set[str]:
        return {i.id for i in self.items if i.checked}

    def wait(self) -> float | None:
        """Seconds until the question goes away, or None while the list is showing."""
        return None if self.confirm_by is None else max(0.0, self.confirm_by - self.clock())

    @property
    def confirming(self) -> bool:
        return self.confirm_by is not None

    def _answer(self, k: str, repeat: bool) -> str | None:
        """A key pressed while the question is showing. Keys that don't answer it do nothing."""
        if self.wait() == 0 or k in (ESCAPE, "q"):
            self.confirm_by = None
        elif k == ENTER and not repeat:
            return "done"
        return None

    def key(self, k: str) -> str | None:
        """Apply one key press. Returns "done", "cancel", or None to keep going.

        An empty key means time passed, or a key with no meaning here was pressed.
        """
        repeat = False
        if k == ENTER:
            now = self.clock()
            repeat = now - self.last_enter < SAME_PRESS_SECONDS
            self.last_enter = now
        if self.confirming:
            return self._answer(k, repeat)
        self.warning = ""
        last = len(self.items) - 1
        if k in (UP, "k"):
            self.cursor = max(0, self.cursor - 1)
        elif k in (DOWN, "j"):
            self.cursor = min(last, self.cursor + 1)
        elif k == PAGE_UP:
            self.cursor = max(0, self.cursor - self.rows)
        elif k == PAGE_DOWN:
            self.cursor = min(last, self.cursor + self.rows)
        elif k in (HOME, "g"):
            self.cursor = 0
        elif k in (END, "G"):
            self.cursor = last
        elif k == SPACE:
            item = self.items[self.cursor]
            item.checked = not item.checked
        elif k == "a":
            every = all(i.checked for i in self.items)
            for i in self.items:
                i.checked = not every
        elif k == ENTER:
            if not self.chosen:
                self.warning = "Tick at least one"
            elif not repeat:
                self.confirm_by = self.clock() + CONFIRM_SECONDS
        elif k in (ESCAPE, "q"):
            return "cancel"
        self.top = min(max(self.top, self.cursor - self.rows + 1), self.cursor)
        return None

    def window(self) -> list[tuple[int, Item]]:
        return list(enumerate(self.items))[self.top : self.top + self.rows]


def _read_key_posix(fd: int, timeout: float | None = None) -> str:
    import select

    if timeout is not None and not select.select([fd], [], [], timeout)[0]:
        return ""
    ch = os.read(fd, 1)
    if ch == b"\x1b":
        # An arrow key arrives as escape plus two or three more bytes, all at once.
        seq = b""
        while select.select([fd], [], [], 0.02)[0]:
            seq += os.read(fd, 1)
            if seq[-1:].isalpha() or seq[-1:] == b"~":
                break
        return {
            b"[A": UP, b"OA": UP, b"[B": DOWN, b"OB": DOWN,
            b"[5~": PAGE_UP, b"[6~": PAGE_DOWN, b"[H": HOME, b"[F": END, b"[1~": HOME, b"[4~": END,
        }.get(seq, ESCAPE if not seq else "")  # fmt: skip
    if ch in (b"\r", b"\n"):
        return ENTER
    if ch == b" ":
        return SPACE
    if ch in (b"\x03", b"\x04", b""):
        raise KeyboardInterrupt
    return ch.decode("utf-8", "ignore")


def _key_reader() -> tuple[Callable[[float | None], str], Callable[[], None]] | None:
    """A function that reads one key and one that puts the terminal back, or None if keys can't be read.

    The reader takes how many seconds to wait, or None for as long as it takes, and returns "" if none came.
    """
    try:
        import termios
        import tty
    except ImportError:
        try:
            import msvcrt
        except ImportError:
            return None

        def read_windows(timeout: float | None) -> str:
            if timeout is not None:
                deadline = time.monotonic() + timeout
                while not msvcrt.kbhit():
                    if time.monotonic() >= deadline:
                        return ""
                    time.sleep(0.02)
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                return {"H": UP, "P": DOWN, "I": PAGE_UP, "Q": PAGE_DOWN, "G": HOME, "O": END}.get(msvcrt.getwch(), "")
            if ch == "\x03":
                raise KeyboardInterrupt
            return {"\r": ENTER, " ": SPACE, "\x1b": ESCAPE}.get(ch, ch)

        return read_windows, lambda: None

    try:
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        termios.tcflush(fd, termios.TCIFLUSH)  # keys pressed before the list was on screen don't answer it
    except (OSError, ValueError, termios.error):
        return None
    return (lambda timeout: _read_key_posix(fd, timeout)), (lambda: termios.tcsetattr(fd, termios.TCSADRAIN, saved))


def column_widths(columns: tuple[str, ...], items: list[Item], numeric: int, squeeze: int | None, space: int) -> list[int]:
    """How wide each column is drawn in `space`. The numbers are never cut short.

    Measured over the whole list, so columns stay put while it scrolls. When it doesn't
    all fit, the `squeeze` column gives way first, then whichever text column is widest.
    """
    widths = [
        min(MAX_COLUMN, max([cell_len(name), *(cell_len(item.cells[i]) for item in items)]))
        for i, name in enumerate(columns)
    ]
    texts = range(len(columns) - numeric)
    over = sum(widths) - space
    if squeeze is not None and over > 0:
        cut = min(over, max(0, widths[squeeze] - MIN_COLUMN))
        widths[squeeze] -= cut
        over -= cut
    while over > 0 and texts:
        widest = max(texts, key=lambda i: widths[i])
        if widths[widest] <= MIN_COLUMN:
            break
        widths[widest] -= 1
        over -= 1
    return widths


def _render(
    box: Checklist,
    title: str,
    columns: tuple[str, ...],
    numeric: int,
    footer: Callable[[set[str]], str],
    keys: str,
    *,
    squeeze: int | None = None,
    width: int = 120,
):
    table = Table.grid(padding=(0, GAP))
    table.add_column(width=MARK)
    space = width - MARK - GAP * len(columns)
    for i, cells in enumerate(column_widths(columns, box.items, numeric, squeeze, space)):
        right = i >= len(columns) - numeric
        table.add_column(justify="right" if right else "left", overflow="ellipsis", no_wrap=True, width=cells)
    table.add_row("", *[Text(c, style="dim") for c in columns])
    for index, item in box.window():
        here = index == box.cursor
        mark = "[green]✓[/green]" if item.checked else "[dim]·[/dim]"
        style = "bold" if here else ("" if item.checked else "dim")
        table.add_row(
            Text.from_markup(f"{'[cyan]❯[/cyan]' if here else ' '} {mark}"),
            *[Text(c, style=style) for c in item.cells],
        )
    more = len(box.items) - box.top - len(box.window())
    lines = [Text(title, style="bold"), table]
    if box.top or more:
        lines.append(Text(f"    {box.top + 1}-{box.top + len(box.window())} of {len(box.items)}", style="dim"))
    lines.append(Text(""))
    lines.append(Text.from_markup(f"[yellow]{escape(box.warning)}[/yellow]" if box.warning else footer(box.chosen)))
    lines.append(Text(keys, style="dim"))
    return Group(*lines)


def _render_question(question: str):
    return Group(Text(question, style="bold"), Text(""), Text("enter to confirm   esc to go back", style="dim"))


def choose(
    console: Console,
    items: list[Item],
    *,
    title: str,
    columns: tuple[str, ...],
    numeric: int = 0,
    squeeze: int | None = None,
    footer: Callable[[set[str]], str],
    question: Callable[[set[str]], str],
    accept: str = "accept",
) -> set[str] | None:
    """Show the checklist and return the ids left ticked, or None if the person backed out.

    The last `numeric` columns are right-aligned. `squeeze` is the column to shorten first
    in a narrow terminal. `footer` is given the ticked ids and
    returns the line shown under the list. `question` is given them too, and returns what
    to ask, as plain text, once Enter is pressed.
    """
    reader = _key_reader()
    if reader is None:
        return choose_by_number(console, items, title=title, question=question)
    read, restore = reader
    box = Checklist(items, rows=max(3, min(len(items), console.size.height - 8)))
    keys = f"↑↓ move   space tick/untick   a all   enter {accept}   q quit"

    def draw():
        if box.confirming:
            return _render_question(question(box.chosen))
        return _render(box, title, columns, numeric, footer, keys, squeeze=squeeze, width=console.size.width)

    try:
        with Live(draw(), console=console, auto_refresh=False, transient=True) as live:
            while True:
                result = box.key(read(box.wait()))
                if result == "done":
                    return box.chosen
                if result == "cancel":
                    return None
                live.update(draw(), refresh=True)
    finally:
        restore()


class Menu:
    """One choice from a short list. Holds the state and knows nothing about terminals."""

    def __init__(self, count: int) -> None:
        self.count = count
        self.cursor = 0

    def key(self, key: str) -> str | None:
        """Take one key. Returns "done" once a row is picked, "cancel" to back out, else None."""
        if key in (UP, "k"):
            self.cursor = (self.cursor - 1) % self.count
        elif key in (DOWN, "j"):
            self.cursor = (self.cursor + 1) % self.count
        elif key == HOME:
            self.cursor = 0
        elif key == END:
            self.cursor = self.count - 1
        elif key == ENTER:
            return "done"
        elif key in (ESCAPE, "q", "Q"):
            return "cancel"
        elif key.isdigit() and 1 <= int(key) <= self.count:
            self.cursor = int(key) - 1
            return "done"
        return None


MENU_KEYS = "↑↓ move   enter choose   q quit"


def render_menu(menu: Menu, options: list[tuple[str, str]], title: str, notes: tuple[str, ...] = ()) -> Group:
    """Each option is a name and a short line beside it. The row under the cursor is marked and bright."""
    width = max(cell_len(name) for name, _ in options)
    lines = [Text(title, style="bold")]
    for n, (name, beside) in enumerate(options):
        here = n == menu.cursor
        row = Text("❯ " if here else "  ", style="bold cyan" if here else "")
        row.append(name + " " * (width - cell_len(name)), style="bold" if here else "")
        row.append("  " + beside, style="" if here else "dim")
        lines.append(row)
    lines += [Text(note, style="dim") for note in notes]
    lines += [Text(""), Text(MENU_KEYS, style="dim")]
    return Group(*lines)


def pick_one(
    console: Console,
    options: list[tuple[str, str]],
    *,
    title: str,
    notes: tuple[str, ...] = (),
    typed: Callable[[], int | None],
) -> int | None:
    """Show the list with the first row under the cursor. Returns the row picked, or None if the person backed out.

    `typed` asks the same thing where single key presses can't be read.
    """
    reader = _key_reader()
    if reader is None:
        return typed()
    read, restore = reader
    menu = Menu(len(options))
    try:
        with Live(render_menu(menu, options, title, notes), console=console, auto_refresh=False, transient=True) as live:
            while True:
                result = menu.key(read(None))
                if result == "done":
                    return menu.cursor
                if result == "cancel":
                    return None
                live.update(render_menu(menu, options, title, notes), refresh=True)
    finally:
        restore()


def parse_numbers(text: str, count: int) -> set[int]:
    """`2 5-7` or `2,5-7` as zero-based indexes. Raises ValueError for anything else."""
    out: set[int] = set()
    for part in text.replace(",", " ").split():
        lo, _, hi = part.partition("-")
        a = int(lo)
        b = int(hi) if hi else a
        if not 1 <= a <= b <= count:
            raise ValueError(part)
        out.update(range(a - 1, b))
    return out


def choose_by_number(
    console: Console,
    items: list[Item],
    *,
    title: str,
    question: Callable[[set[str]], str],
    ask: Callable[[str], str] | None = None,
) -> set[str] | None:
    """The same choice for a terminal that can't send single keys: type the numbers to leave out."""
    ask = ask or console.input
    items = [item for item in items if item.checked] or items
    table = Table.grid(padding=(0, 2))
    for n, item in enumerate(items, 1):
        table.add_row(Text(str(n), style="dim"), *[Text(c) for c in item.cells])
    console.print(Text(title, style="bold"))
    console.print(table)
    while True:
        try:
            answer = ask("Numbers to leave out, like 2 5-7 (Enter for none, q to quit): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if answer.lower() in ("q", "quit"):
            return None
        try:
            out = parse_numbers(answer, len(items))
        except ValueError:
            console.print("[yellow]Use numbers from the list.[/yellow]")
            continue
        chosen = {item.id for n, item in enumerate(items) if n not in out}
        if not chosen:
            console.print("[yellow]Keep at least one.[/yellow]")
            continue
        try:
            if ask(escape(f"{question(chosen)} [y/N] ")).strip().lower() in ("y", "yes"):
                return chosen
        except (EOFError, KeyboardInterrupt):
            pass
        return None
