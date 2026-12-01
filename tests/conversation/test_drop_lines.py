import json
import random
from pathlib import Path

import pytest

from drop_lines import DropLines, human_size, sniff

REAL = Path(__file__).resolve().parents[2] / "documents" / "drop_lines.json"


@pytest.mark.parametrize("aggression, joins, stays_out", [(0, "sweet", "salty"), (29, "sweet", "salty"), (30, "salty", "sweet")])
def test_the_mood_follows_aggression_and_every_slot_is_filled(aggression, joins, stays_out):
    lines = json.loads(REAL.read_text())
    d, seen = DropLines(str(REAL), random.Random(1)), []
    raw = set()
    for _ in range(300):
        seen.append(d.pick("notes.txt", 83279, "Andy", aggression))
        raw.add(d.recent[-1])
    assert raw == set(lines["any"] + lines[joins]) and not raw & set(lines[stays_out])
    assert not any("{" in s or not s for s in seen)


def test_recent_lines_do_not_come_back():
    d, got = DropLines(str(REAL), random.Random(2)), []
    for _ in range(200):
        d.pick("a.txt", 1, "Andy")
        assert d.recent[-1] not in got[-6:]
        got.append(d.recent[-1])


def test_big_files_have_their_own_lines_and_never_run_out():
    d, big = DropLines(str(REAL), random.Random(3)), json.loads(REAL.read_text())["big"]
    for _ in range(20):
        assert d.pick("a.txt", 1, "Andy", kind="big")
        assert d.recent[-1] in big


def test_a_strange_file_name_is_shown_as_it_is(tmp_path):
    p = tmp_path / "l.json"
    p.write_text('{"any": ["Got {name}."]}')
    assert DropLines(str(p)).pick("{user} {0}.txt", 1, "Andy") == "Got {user} {0}.txt."


@pytest.mark.parametrize("content", [None, "not json", '{"any": []}', "{}"])
def test_missing_or_broken_lines_are_silent(tmp_path, content):
    p = tmp_path / "l.json"
    if content is not None:
        p.write_text(content)
    assert DropLines(str(p)).pick("a", 1, "Andy") == ""


def test_sizes():
    assert [human_size(n) for n in (0, 999, 83279, 5 * 1024 ** 2)] == ["0 bytes", "999 bytes", "81.3 KB", "5.0 MB"]


@pytest.mark.parametrize("name, nameless", [("notes", True), ("Makefile", True), (".bashrc", True), ("a.txt", False), ("v1.2", False)])
def test_a_name_without_an_extension_is_teased(name, nameless):
    d, pool = DropLines(str(REAL), random.Random(4)), json.loads(REAL.read_text())["nameless"]
    last = None
    for _ in range(40):
        assert d.pick(name, 10, "Andy")
        assert (d.recent[-1] in pool) == nameless and d.recent[-1] != last
        last = d.recent[-1]


def test_unreadable_and_big_win_over_nameless():
    d, lines = DropLines(str(REAL), random.Random(5)), json.loads(REAL.read_text())
    for kind in ("big", "unreadable"):
        d.pick("notes", 10, "Andy", kind=kind)
        assert d.recent[-1] in lines[kind]


@pytest.mark.parametrize("head, mime", [(b"%PDF-1.7", "application/pdf"), (b"\x89PNG\r\n\x1a\n00", "image/png"), (b"\xff\xd8\xff\xe0", "image/jpeg"),
                                        (b"RIFF0000WEBPVP8 ", "image/webp"), (b"RIFF0000WAVEfmt ", None), (b"hello", None), (b"", None)])
def test_sniff(tmp_path, head, mime):
    (tmp_path / "f").write_bytes(head)
    assert sniff(str(tmp_path / "f")) == mime
