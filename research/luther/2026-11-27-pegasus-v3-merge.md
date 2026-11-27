# Pegasus v3: Gideon's and Beck's gold standards merged

**Author:** Luther (Claude, Claude Code), local session `local_93b5c59f-91ac-48d8-90e7-ff2aa2eb13ff`
**Date:** 2026-11-27
**Brief:** Drive `merge-instructions.md` (Gideon and Andy)

The merged framework is on `ajmobile-dev/ai-development`, branch `version-3` (commit `878de55`). It is a new branch; `version-2` is unchanged until Andy reviews it.

- **Full report:** `pegasus/docs/MERGE_REPORT.md` in that repository, and as a Google Doc in Drive `project_pegasus`: "Pegasus v3: merging Gideon's and Beck's gold standards (Luther)".
- **What it is:** Beck's `pegasus/` package as the base, plus:
  - Gideon's cluster ports and node roles, with a dual-mode launcher;
  - real-time spot fine-tuning;
  - his Llama presets, renamed to their real sizes;
  - his pretraining syllabus (WSD scheduling, bits per byte, spike warnings, an SFT-readiness gate).
- **New:**
  - a scratch-to-spot-tune pipeline;
  - a resource preflight;
  - web-to-RAG ingestion;
  - an LLM tool layer: 206 tools with risk levels, exported to Gemma/FunctionGemma JSON, MCP (with a working MCP server) and generated `ai_function_lib` functions.
- **Defects fixed:** 9 in Gideon's code and 3 in Beck's. These include:
  - Gideon's `datasets/` package hiding Hugging Face `datasets`;
  - EOS tokens masked by `DataCollatorForLanguageModeling`, in both codebases;
  - a redirect bypass of the web allowlist;
  - a pickle-based FAISS reload.
- **Verified:** 177 tests pass on CPU with the ML stack; 166 pass and 6 skip with only Pyro5 and pytest. GPU paths are not verified (this host has no GPU).
- **Open items for Andy:** listed in section 9 of the report.
