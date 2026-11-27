import pytest

from pegasus.utilities import prompt_templates
from pegasus.utilities.file_utils import FileUtils
from pegasus.utilities.system_utils import SystemUtils
from pegasus.utilities.web_utils import check_url, clean_filename, extract_links


def test_list_and_head(data_root):
    (data_root / "d").mkdir()
    (data_root / "d" / "a.txt").write_text("1\n2\n3\n")
    (data_root / "d" / ".hidden.txt").write_text("x")
    (data_root / "d" / "b.json").write_text("{}")
    fu = FileUtils()
    assert fu.list_files("d", r"\.txt$") == [str(data_root / "d" / "a.txt")]
    assert fu.head("d/a.txt", 2) == ["1", "2"]
    assert fu.line_count("d/a.txt") == {"path": "d/a.txt", "lines": 3, "blank_lines": 0}


def test_split_file_keeps_every_line(data_root):
    lines = [f"line {i}" for i in range(1, 18)] + ["", "  "]
    (data_root / "big.txt").write_text("\n".join(lines) + "\n")
    result = FileUtils().split_file("big.txt", parts=8)
    assert result["total_lines"] == 17
    assert sum(f["lines"] for f in result["files"]) == 17  # the old splitter lost the last line
    last = (data_root / "big_parts" / "8.txt").read_text().splitlines()
    assert last[-1] == "line 17"


def test_clean_blank_lines(data_root):
    (data_root / "c.txt").write_text("a\n\n  \nb  \n")
    out = FileUtils().clean_blank_lines("c.txt")
    assert out["kept_lines"] == 2 and out["dropped_blank_lines"] == 2
    assert (data_root / "c.clean.txt").read_text() == "a\nb\n"


def test_bytes_round_trip(data_root):
    fu = FileUtils()
    fu.write_bytes("bin/x.bin", b"\x00\xffdata")
    assert fu.read_bytes("bin/x.bin") == {"data": "AP9kYXRh", "encoding": "base64"}


def test_system_memory_is_serializable():
    mem = SystemUtils().memory()
    assert mem["total_bytes"] > 0 and isinstance(mem["available_human"], str)


def test_web_allowlist(monkeypatch):
    assert check_url("https://archive.org/download/x")
    with pytest.raises(PermissionError):
        check_url("https://example.com/")
    with pytest.raises(PermissionError):
        check_url("file:///etc/passwd")
    monkeypatch.setenv("BECK_WEB_ALLOWLIST", "example.com")
    assert check_url("https://sub.example.com/a")


def test_links_and_filenames():
    page = '<a href="vol%2001_djvu.txt">1</a><a href="x.pdf">2</a><a href="/abs/vol-2.txt">3</a>'
    links = extract_links(page, "https://archive.org/download/eb", ".txt")
    assert links == ["https://archive.org/abs/vol-2.txt", "https://archive.org/download/eb/vol%2001_djvu.txt"]
    assert clean_filename("Vol%2001_djvu.txt") == "vol-01.txt"


def test_prompt_templates():
    msgs = prompt_templates.rag_messages("What is GGMA?", ["GGMA is new code.", " "])
    assert msgs[0]["role"] == "system" and "GGMA is new code." in msgs[0]["content"]
    assert prompt_templates.context_qa_messages("q")[-1] == {"role": "user", "content": "q"}
    tool_msgs = prompt_templates.tool_call_messages("weather?", [prompt_templates.WEATHER_TOOL_EXAMPLE])
    assert "get_weather" in tool_msgs[0]["content"]


def test_audio_wav_helpers():
    np = pytest.importorskip("numpy")
    from pegasus.utilities.speech_audio import add_echo, pcm16_wav, read_wav

    tone = np.sin(np.linspace(0, 100, 1600)).astype("float32") * 0.5
    samples, rate = read_wav(pcm16_wav(tone, 16000))
    assert rate == 16000 and len(samples) == 1600
    assert abs(float(samples[100]) - float(tone[100])) < 1e-3
    assert len(add_echo(tone, 16000)) == 1600 + 800
