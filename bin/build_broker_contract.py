#!/python/.venv/bin/python
"""
Writes broker_contract.xml (repo root): every call a client can make on the broker, read from the code itself.

    python bin/build_broker_contract.py

What it reads: the methods Pyro5 really exposes on Gemma4Server (objectId "void") and ConversationService (objectId
"conversation"), with their parameters, types, defaults, return types, docstrings and whether they stream; and the
data shapes those calls exchange (TimelineEntry, SessionConfig, the turn events, the enums, the error codes).
Run it after changing either class, so the contract never drifts from the code.

Author: Luther (Claude, Claude Code), 2026-12-02.
"""
import dataclasses
import datetime
import inspect
import re
import subprocess
import sys
import tempfile
import typing
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "custom_libs"))
OUT = REPO / "broker_contract.xml"

argv, sys.argv = sys.argv, ["x", "-c", "/dev/null", "-afl", tempfile.mkdtemp()]    # gemma4_server reads argv on import
try:
    import Pyro5.server
    from gemma4_server import Gemma4Server
    from conversation import model
    from conversation.service import ConversationService
finally:
    sys.argv = argv

# Python type -> a language-neutral wire type (what serpent sends and a client should expect)
WIRE = [(r"^(str)$", "string"), (r"^(int)$", "integer"), (r"^(float)$", "number"), (r"^(bool)$", "boolean"),
        (r"^(dict|Dict.*|dict\[.*)$", "object"), (r"^(list|List.*|list\[.*|tuple.*|Tuple.*)$", "array"),
        (r"^(bytes|bytearray)$", "bytes"), (r"^None$", "null"), (r"^(Iterator|Generator|Iterable).*", "stream"),
        (r"^numpy\.ndarray$", "bytes"), (r"^(TimelineEntry|SessionRecord|SessionConfig)$", "object")]

# Conversation calls are one-line delegates: where the service method has no docstring or return type, the session's
# (or registry's) method of the same name has them.
from conversation.session import ConversationSession  # noqa: E402
from conversation.registry import SessionRegistry  # noqa: E402
DELEGATES = {"conversation": (ConversationSession, SessionRegistry)}

# Summaries for methods that have no docstring anywhere (read from their code, 2026-12-02). (summary, returns or None)
CURATED = {
    ("conversation", "open_session"): ("Opens a session for this persona and client, or resumes the client's open one. "
                                       "options override the session settings (see SessionConfig).",
                                       "dict {session_id, resumed, last_seq}"),
    ("conversation", "resume_session"): ("Resumes a known session (SessionNotFound if it is not).",
                                         "dict {session_id, resumed: true, last_seq, status}"),
    ("conversation", "get_session_status"): ("The session's status.", None),
    ("conversation", "clear_session"): ("Empties the session's history.", "dict {cleared: count}"),
    ("conversation", "close_session"): ("Closes the session.", "dict {closed: true}"),
    ("conversation", "get_history"): ("The session's timeline after since_seq, oldest first, at most limit entries.",
                                      "array of TimelineEntry"),
    ("conversation", "ping"): ("Liveness check.", "dict {ok: true, loaded_sessions}"),
    ("conversation", "submit_text"): ("A typed or spoken (already transcribed) turn: stores the words and answers. Streams "
                                      "TurnEvents: turn_started, sentence items (and token items with options.emit_tokens), "
                                      "then turn_committed or error. With tools_in_turns=auto a tool may run first; its "
                                      "TOOL_CALL and TOOL_RESULT appear in the timeline.", None),
    ("conversation", "submit_audio"): ("A spoken turn as raw audio (bytes plus sample_rate, dtype, shape), heard by the model "
                                       "(or transcribed first on a two-model broker; options.transcript skips that). "
                                       "Streams TurnEvents like submit_text.", None),
    ("conversation", "submit_video"): ("A camera clip (motion JPEG) for the perception lane: described and kept on the "
                                       "timeline, never answered aloud. Dropped while another description is running.",
                                       "dict {dropped, entry: TimelineEntry or null, speak}"),
    ("conversation", "submit_image"): ("A shared picture: a NOTICE goes on the timeline at once, then its description. "
                                       "A reply asked meanwhile waits up to image_wait_s for it.", "dict {entry: TimelineEntry}"),
    ("conversation", "submit_document"): ("A shared file's text: kept in the Context Bank, or in long-term memory when too "
                                          "big. options.summarize adds a summary entry (it waits for a picture being described).",
                                          "dict {accepted, file_tokens, entry, summary_entry, message}"),
    ("void", "inference"): ("One chat completion; returns the reply text.", None),
    ("void", "inference_and_get_response_object"): ("One chat completion; returns llama-server's whole response "
                                                    "(OpenAI chat.completion shape). stream=true streams chunks.",
                                                    "dict (chat.completion)"),
    ("void", "emote_inference"): ("A structured reply: JSON {emotion, statement}, emotion from a fixed list. "
                                  "stream=true streams the JSON as it is generated.", "dict (chat.completion)"),
    ("void", "image_inference"): ("Asks about one image (bytes: JPEG, PNG ...).", "dict (chat.completion)"),
    ("void", "video_inference"): ("Asks about a motion-JPEG clip; up to max_frames frames are sampled.", None),
    ("void", "video_inference_v2"): ("The same call as video_inference (an alias).", None),
    ("void", "video_inference_payload"): ("Like video_inference, with a full message list (history) instead of one prompt.",
                                          None),
    ("void", "audio_inference"): ("Asks about a sound clip: raw sample bytes plus sample_rate, dtype and shape. "
                                  "Needs a model with audio (Gemma 4 E2B, E4B, 12B).", "dict (chat.completion)"),
    ("void", "audio_input_inference"): ("A spoken turn: the clip is added to messages as the user's turn and answered. "
                                        "Returns the text, or the whole response when return_full_response=true.",
                                        "string or dict"),
    ("void", "get_text_content"): ("Helper: the reply text of a chat.completion dict (a client can do this itself).", None),
    ("void", "system_instruction"): ("Helper: [{role: developer, content: instructions}].", None),
    ("void", "user_message"): ("Helper: {role: user, content: prompt}.", None),
    ("void", "basic_message"): ("Helper: a developer message plus a user message.", None),
    ("void", "clear_context_bank"): ("Empties the Context Bank (uploaded files kept in every prompt).", None),
    ("void", "get_context_bank_status"): ("What the Context Bank holds and its token use.", None),
    ("void", "remove_from_context_bank"): ("Removes one file from the Context Bank; true if it was there.", None),
}


def type_name(annotation) -> str:
    if annotation is inspect.Parameter.empty or annotation is inspect.Signature.empty:
        return "any"
    if isinstance(annotation, str):
        return annotation
    return re.sub(r"\btyping\.", "", getattr(annotation, "__name__", None) or str(annotation))


def wire_type(py: str) -> str:
    py = py.strip()
    m = re.fullmatch(r"Optional\[(.*)\]", py) or re.fullmatch(r"(.*)\s*\|\s*None", py)
    if m:
        return wire_type(m.group(1)) + "?"
    if py in ("any", "Any"):
        return "any"
    if py.startswith("array of"):
        return "array"
    if " or " in py:
        return "any"
    for pattern, name in WIRE:
        if re.match(pattern, py):
            return name
    return "any"


def summary(doc: str | None) -> str:
    """The first paragraph of a docstring, on one line."""
    if not doc:
        return ""
    first = inspect.cleandoc(doc).split("\n\n", 1)[0]
    return " ".join(first.split())


def streams(func, sig) -> bool:
    inner = inspect.unwrap(func)
    ret = type_name(sig.return_annotation)
    return inspect.isgeneratorfunction(inner) or bool(re.match(r"(Iterator|Generator|Iterable)", ret))


def method_element(parent, object_id, cls, name):
    func = getattr(cls, name)
    sig = inspect.signature(inspect.unwrap(func))
    ret = type_name(sig.return_annotation)
    is_stream = streams(func, sig)
    text, source = summary(inspect.getdoc(inspect.unwrap(func))), "docstring"
    for owner in DELEGATES.get(object_id, ()):
        target = getattr(owner, name, None)
        if target is None or not callable(target):
            continue
        tsig = inspect.signature(inspect.unwrap(target))
        if ret == "any" and type_name(tsig.return_annotation) != "any":
            ret = type_name(tsig.return_annotation)
        is_stream = is_stream or streams(target, tsig)
        if not text and summary(inspect.getdoc(inspect.unwrap(target))):
            text, source = summary(inspect.getdoc(inspect.unwrap(target))), f"delegate:{owner.__name__}.{name}"
        break
    curated = CURATED.get((object_id, name))
    if curated and not text:
        text, source = curated[0], "curated"
    if curated and curated[1] and (ret == "any" or not text or source == "curated"):
        ret = curated[1]
    first = ret if ret.startswith("array of") or " or " in ret else ret.split(" ")[0]     # "dict {...}" -> "dict"
    wire = "stream" if is_stream else wire_type(first)
    m = ET.SubElement(parent, "method", name=name, returns=ret, wire=wire, streams=str(is_stream).lower())
    ET.SubElement(m, "summary", source=source).text = text
    for p in sig.parameters.values():
        if p.name in ("self", "cls") or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        t = type_name(p.annotation)
        attrs = {"name": p.name, "type": t, "wire": wire_type(t),
                 "required": str(p.default is inspect.Parameter.empty).lower()}
        if p.default is not inspect.Parameter.empty:
            attrs["default"] = repr(p.default)
        ET.SubElement(m, "param", attrs)


def pyro_object(root, object_id, cls, source, note):
    o = ET.SubElement(root, "object", id=object_id, uri=f"PYRO:{object_id}@{{host}}:{{port}}", python_class=cls.__name__,
                      source=source)
    ET.SubElement(o, "summary").text = note
    for name in sorted(Pyro5.server._get_exposed_members(cls, only_exposed=True)["methods"]):
        method_element(o, object_id, cls, name)


def dataclass_record(types, cls, note):
    r = ET.SubElement(types, "record", name=cls.__name__)
    ET.SubElement(r, "summary").text = note
    hints = typing.get_type_hints(cls, vars(model))
    for f in dataclasses.fields(cls):
        t = type_name(hints.get(f.name, f.type))
        attrs = {"name": f.name, "type": t, "wire": wire_type(t)}
        if f.default is not dataclasses.MISSING:
            attrs["default"] = repr(f.default.value if hasattr(f.default, "value") else f.default)
        elif f.default_factory is not dataclasses.MISSING:
            attrs["default"] = "generated" if f.name.endswith("_id") or f.name.endswith("_at") else repr(f.default_factory())
        ET.SubElement(r, "field", attrs)


def build() -> ET.Element:
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    root = ET.Element("broker-contract", project="Project Void", version="1",
                      generated=datetime.date.today().isoformat(), source_commit=commit,
                      generator="bin/build_broker_contract.py")
    ET.SubElement(root, "summary").text = (
        "Every call a client can make on the Void broker, generated from the code. Language independent: a client in "
        "any language speaks Pyro5 to these objects (or the HTTP mapping in docs/contracts/backend-contract.md section 3.8). "
        "Do not edit by hand; run the generator.")

    t = ET.SubElement(root, "transport", protocol="Pyro5", serializer="serpent", host="zeus", port="3180")
    for text in [
        "Both objects live in one Pyro5 daemon (bin/gemma-server.start): PYRO:void@zeus:3180 and PYRO:conversation@zeus:3180.",
        "Every method is a remote call: proxy.method(args). Positional or keyword arguments, as in the signatures below.",
        "streams=\"true\": the call returns a remote iterator (Pyro5 item streaming). Iterate it to receive the items "
        "as they are produced; closing it early stops the work on the broker.",
        "bytes travel as {\"data\": \"<base64>\", \"encoding\": \"base64\"} (serpent). Clients decode it; the broker "
        "accepts plain bytes or that dict for every bytes parameter.",
        "numpy arrays (audio) are sent as raw bytes plus sample_rate, dtype (e.g. \"float32\", \"int16\") and shape.",
        "Errors on the conversation object arrive as RuntimeError(\"[Code] message\"); the codes are listed below.",
        "messages (void object): a list of {\"role\": \"system\"|\"developer\"|\"user\"|\"assistant\", \"content\": string or "
        "a list of parts}. Parts: {\"type\": \"text\", \"text\": ...} and {\"type\": \"image_url\", \"image_url\": {\"url\": "
        "\"data:image/jpeg;base64,...\"}} (also data:audio/wav for sound).",
        "The conversation object is the normal client path (sessions, memory, barge-in, tools in turns). The void object "
        "is the lower-level model gateway; Gemma4DualServer (custom_libs/gemma4_DualServer.py) has the identical interface.",
    ]:
        ET.SubElement(t, "note").text = text

    pyro_object(root, "conversation", ConversationService, "custom_libs/conversation/service.py",
                summary(ConversationService.__doc__ or inspect.getmodule(ConversationService).__doc__))
    pyro_object(root, "void", Gemma4Server, "custom_libs/gemma4_server.py",
                summary(Gemma4Server.__doc__) or "The model gateway: chat, streaming, images, video, audio, tools, budgets.")

    types = ET.SubElement(root, "types")
    for enum in (model.EntryKind, model.Modality, model.EntryStatus):
        e = ET.SubElement(types, "enum", name=enum.__name__)
        for member in enum:
            ET.SubElement(e, "value", name=member.value)
    dataclass_record(types, model.TimelineEntry, "One numbered event in a session (get_history returns these as dicts).")
    dataclass_record(types, model.SessionConfig, "Session settings: open_session options override these defaults; "
                                                 "the broker host's init file sets them per host (\"conversation\" block).")
    ev = ET.SubElement(types, "record", name="TurnEvent")
    ET.SubElement(ev, "summary").text = ("Items streamed by submit_text and submit_audio, in order: turn_started, then "
                                         "token (if options.emit_tokens) and sentence items, then turn_committed or error.")
    for func, extra in [(model.ev_started, ""), (model.ev_token, ""), (model.ev_sentence, ""),
                        (model.ev_committed, "status: COMMITTED, INTERRUPTED or FAILED"), (model.ev_error, "")]:
        src = inspect.getsource(func)
        kind = re.search(r'"type": "(\w+)"', src).group(1)
        keys = re.findall(r'"(\w+)":', src)
        v = ET.SubElement(ev, "variant", type=kind, keys=", ".join(k for k in keys if k != "type"))
        if extra:
            v.set("note", extra)

    errors = ET.SubElement(root, "errors", format="RuntimeError(\"[Code] message\")")
    src = "".join(p.read_text() for p in (REPO / "custom_libs" / "conversation").glob("*.py"))
    for code in sorted(set(re.findall(r'ConversationError\("([A-Za-z]+)"', src)) | {"InvalidArgument", "InferenceFailed"}):
        ET.SubElement(errors, "code", name=code)
    return root


def main() -> int:
    root = build()
    ET.indent(root, space="  ")
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    OUT.write_text(xml)
    n = {o.get("id"): len(o.findall("method")) for o in root.findall("object")}
    print(f"{OUT.relative_to(REPO)}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
