from __future__ import annotations

import io
import os
import sys

import pytest
from rich.console import Console
from rich.text import Text

from surrender import picker, projects


def items(n: int = 5) -> list[picker.Item]:
    return [picker.Item(f"p{i}", (f"project {i}", "1")) for i in range(n)]


def press(box: picker.Checklist, *keys: str) -> str | None:
    result = None
    for k in keys:
        result = box.key(k)
    return result


def test_everything_starts_ticked_and_space_unticks_the_row_under_the_cursor():
    box = picker.Checklist(items())
    assert box.chosen == {"p0", "p1", "p2", "p3", "p4"}
    assert press(box, picker.DOWN, picker.SPACE, "j", "j", picker.SPACE) is None
    assert box.chosen == {"p0", "p2", "p4"}


class Clock:
    """Time that only moves when told to."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def asked(clock: Clock) -> picker.Checklist:
    """A list where Enter was pressed and the question has been up for a second."""
    box = picker.Checklist(items(), clock=clock)
    assert press(box, picker.ENTER) is None
    clock.now += 1
    return box


def test_enter_asks_first_and_a_second_enter_confirms():
    clock = Clock()
    box = picker.Checklist(items(), clock=clock)
    assert not box.confirming and box.wait() is None
    assert press(box, picker.ENTER) is None
    assert box.confirming and box.wait() == pytest.approx(10)
    clock.now += 9.9
    assert press(box, picker.ENTER) == "done"


def test_the_question_goes_back_to_the_list_on_escape_or_after_ten_seconds():
    clock = Clock()
    for back in (picker.ESCAPE, "q"):
        box = asked(clock)
        assert press(box, back) is None
        assert not box.confirming and len(box.chosen) == 5

    box = asked(clock)
    clock.now += 9
    assert press(box, "") is None
    assert not box.confirming and box.wait() is None

    # An Enter that lands just as the time runs out doesn't upload
    box = asked(clock)
    clock.now += 9.1
    assert press(box, picker.ENTER) is None
    assert not box.confirming


def test_other_keys_leave_the_question_and_the_list_alone():
    clock = Clock()
    box = asked(clock)
    assert press(box, picker.DOWN, picker.SPACE, "a", "") is None
    assert box.confirming and box.wait() == pytest.approx(9)
    assert box.cursor == 0 and len(box.chosen) == 5


def test_a_double_tap_or_a_held_enter_cannot_skip_the_question():
    clock = Clock()
    box = picker.Checklist(items(), clock=clock)
    for _ in range(60):
        assert press(box, picker.ENTER) is None
        clock.now += 0.1
    assert box.confirming
    clock.now += 0.5
    assert press(box, picker.ENTER) == "done"


@pytest.mark.skipif(sys.platform == "win32", reason="reads a POSIX file descriptor")
def test_reading_a_key_gives_up_after_the_wait():
    r, w = os.pipe()
    try:
        assert picker._read_key_posix(r, 0.01) == ""
        os.write(w, b"\n")
        assert picker._read_key_posix(r, 1.0) == picker.ENTER
    finally:
        os.close(r)
        os.close(w)


def test_a_toggles_all_and_enter_needs_at_least_one():
    box = picker.Checklist(items())
    press(box, "a")
    assert box.chosen == set()
    assert press(box, picker.ENTER) is None
    assert box.warning == "Tick at least one" and not box.confirming
    press(box, "a")
    assert len(box.chosen) == 5 and not box.warning
    assert press(box, "q") == "cancel"
    assert press(box, picker.ESCAPE) == "cancel"


def test_a_long_list_scrolls_to_keep_the_cursor_in_view():
    box = picker.Checklist(items(40), rows=5)
    press(box, *[picker.DOWN] * 9)
    assert box.cursor == 9
    assert [i for i, _ in box.window()] == [5, 6, 7, 8, 9]
    press(box, picker.END)
    assert [i for i, _ in box.window()] == [35, 36, 37, 38, 39]
    press(box, picker.PAGE_UP, picker.UP)
    assert box.cursor == 33 and box.window()[0][0] == 33
    press(box, picker.HOME, picker.UP)
    assert box.cursor == 0 and box.top == 0


def test_numbers_can_be_typed_where_keys_cannot_be_read():
    assert picker.parse_numbers("2 5-7", 9) == {1, 4, 5, 6}
    assert picker.parse_numbers("1,3", 3) == {0, 2}
    assert picker.parse_numbers("", 3) == set()
    for bad in ("0", "4", "3-2", "x"):
        with pytest.raises(ValueError):
            picker.parse_numbers(bad, 3)

    answers, prompts = iter(["9", "2 4-5", "y"]), []

    def ask(prompt: str) -> str:
        prompts.append(Text.from_markup(prompt).plain)
        return next(answers)

    console = Console(file=io.StringIO())
    chosen = picker.choose_by_number(
        console, items(), title="Projects", question=lambda ids: f"Upload {len(ids)}?", ask=ask
    )
    assert chosen == {"p0", "p2"}
    assert prompts[-1] == "Upload 2? [y/N] "
    assert picker.choose_by_number(console, items(), title="P", question=str, ask=lambda _: "q") is None


def test_a_project_is_named_the_way_a_person_would_type_it(tmp_path):
    repo = projects.of_session(
        "/work/widget/src",
        {"repo_fingerprint": "abc", "display_name": "example-dev/widget", "repo_root": "/work/widget",
         "repo_id": "github.com/example-dev/widget", "on_github": True},
    )  # fmt: skip
    folder = projects.of_session(str(tmp_path / "notes") + "/", None)
    twin = projects.of_session("/elsewhere/notes", None)
    loose = projects.of_session(None, None)
    everything = [repo, folder, twin, loose]

    assert repo["name"] == "example-dev/widget" and folder["name"] == "notes" and loose["name"] == "No folder"
    assert len({p["id"] for p in everything}) == 4
    assert projects.of_session(str(tmp_path / "notes"), None)["id"] == folder["id"]

    for typed in ("example-dev/widget", "Example-Dev/Widget", "github.com/example-dev/widget",
                  "https://github.com/example-dev/widget.git", "/work/widget", repo["id"]):  # fmt: skip
        assert projects.resolve(everything, [typed]) == {repo["id"]}
    assert projects.resolve(everything, ["no folder", str(tmp_path / "notes")]) == {loose["id"], folder["id"]}
    with pytest.raises(ValueError, match="matches 2 projects"):
        projects.resolve(everything, ["notes"])
    with pytest.raises(ValueError, match="No project named"):
        projects.resolve(everything, ["widget"])


COLUMNS = ("Project", "Where", "Agent", "Sessions", "Tokens", "On GitHub")
ROWS = [
    picker.Item("1", ("example-dev/widget-factory", "github.com/example-dev/widget-factory", "Claude Code", "1,472", "15.7M", "Yes")),
    picker.Item("2", ("notes", "~/Documents/notes", "Claude Code, Codex, Cursor", "3", "492K", "No")),
]


def drawn(width: int) -> list[str]:
    console = Console(width=width, file=io.StringIO(), color_system=None)
    box = picker.Checklist(ROWS)
    console.print(picker._render(box, "Projects", COLUMNS, 3, lambda _: "", "", squeeze=1, width=width))
    return console.file.getvalue().splitlines()


def test_every_column_is_shown_whole_when_there_is_room():
    lines = drawn(130)
    for item in ROWS:
        assert any(all(cell in line for cell in item.cells) for line in lines)


@pytest.mark.parametrize("width", [80, 90, 100, 112])
def test_a_narrow_terminal_shortens_where_first_and_never_the_numbers(width: int):
    lines = drawn(width)
    assert all(len(line.rstrip()) <= width for line in lines)
    assert all(name in lines[1] for name in COLUMNS)
    assert "Claude Code " in lines[2] and lines[2].split()[-3:] == ["1,472", "15.7M", "Yes"]
    assert lines[3].split()[-3:] == ["3", "492K", "No"]
    if width >= 112:
        assert "example-dev/widget-factory " in lines[2]
