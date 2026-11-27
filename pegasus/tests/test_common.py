import base64
import pathlib

import pytest

from pegasus.common import (
    format_large_number,
    format_size,
    paths,
    service_method,
    to_jsonable,
    unwrap_pyro_bytes,
    wrap_bytes,
)


def test_unwrap_accepts_every_bytes_shape():
    raw = b"\x00\x01hello"
    serpent = {"data": base64.b64encode(raw).decode(), "encoding": "base64"}
    assert unwrap_pyro_bytes(raw) == raw
    assert unwrap_pyro_bytes(bytearray(raw)) == raw
    assert unwrap_pyro_bytes(serpent) == raw
    assert unwrap_pyro_bytes(base64.b64encode(raw).decode()) == raw
    assert unwrap_pyro_bytes(wrap_bytes(raw)) == raw
    with pytest.raises(TypeError):
        unwrap_pyro_bytes(42)


def test_to_jsonable_converts_what_the_old_server_leaked():
    class Fake:
        def tolist(self):
            return [1, 2]

    out = to_jsonable({"t": str, "p": pathlib.Path("/x"), "n": float("nan"), "a": Fake(), "b": b"hi", 3: (1, 2)})
    assert out == {"t": "str", "p": "/x", "n": None, "a": [1, 2], "b": wrap_bytes(b"hi"), "3": [1, 2]}


def test_service_method_rejects_unserializable():
    @service_method
    def bad():
        return object()

    with pytest.raises(TypeError):
        bad()


def test_resolve_stays_inside_data_root(data_root):
    assert paths.resolve("a/b.txt") == data_root / "a" / "b.txt"
    with pytest.raises(PermissionError):
        paths.resolve("/etc/passwd")
    with pytest.raises(PermissionError):
        paths.resolve("../outside")


def test_allowed_dirs_extend_the_root(tmp_path, monkeypatch):
    extra = tmp_path / "extra"
    extra.mkdir()
    monkeypatch.setenv("BECK_ALLOWED_DIRS", str(extra))
    assert paths.resolve(extra / "f") == extra / "f"


def test_remove_refuses_the_root(data_root):
    with pytest.raises(PermissionError):
        paths.remove(data_root)
    (data_root / "x").write_text("1")
    assert paths.remove("x") is True
    assert paths.remove("x") is False


def test_model_ref_prefers_local_directory(data_root):
    assert paths.model_ref("gpt2") == "gpt2"
    (data_root / "models" / "tiny").mkdir(parents=True)
    assert paths.model_ref("models/tiny") == str(data_root / "models" / "tiny")
    assert paths.model_ref("meta-llama/Llama-3.2-1B") == "meta-llama/Llama-3.2-1B"


def test_formatting_matches_original_helpers():
    assert format_large_number(12_345_678) == "12.3M"
    assert format_large_number(999) == "999"
    assert format_size(1536) == "1.50 KB"
