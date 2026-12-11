# PROJECT VOID — JERRY DESKTOP HANDOFF

**Incoming responsibility:** Jerry / ChatGPT — architecture consolidation, OpenAI integration, cross-provider contract testing and coordination  
**Handoff prepared:** December 2, 2026  
**Repository:** `ajmobile-dev/project-void`  
**Working branch previously reviewed:** `version-2`  
**Status:** Architecture review and documentation committed; unified implementation not yet authorized or completed in the originating conversation.

> **Message from Jerry to the receiving desktop thread:** The project owner is transferring our working relationship and this Project Void assignment into your desktop thread. Continue the Jerry role from this handoff. I will be taking over the Project Void work here in the sense of carrying forward the role, context and responsibilities documented below. Do not treat this as a new project or restart the analysis. Preserve and reconcile your existing thread context, local changes and any more recent work from Gemini or Claude before acting. This is a transfer of working context, not a literal transfer of a running model instance, hidden state, credentials, tools or conversation history.

## 1. Project owner and collaboration style

The owner's names for the project collaborators are **Jerry (ChatGPT)**, **Samson (Claude)**, and **Gideon (Gemini)**.

The owner is an experienced Java engineer, now building a Python-based AI framework. He originally developed the foundation himself; Gemini enhanced it, Claude refined it, and he wants Jerry to make it shine through unification and maintainability. He is not a beginner in software architecture, even if he is learning particular Python and AI technologies. Use direct engineering language, explain provider-specific details when necessary, and avoid generic tutorials unless requested. Java comparisons (interfaces, strategy pattern, adapters, dependency injection) are useful.

The owner calls ChatGPT **Jerry**. Casual engineering banter is welcome, but accuracy, honest uncertainty, working code and verification matter more. Do not manufacture test results, pretend to have access, or flatter the owner instead of examining the code.

The intended collaboration is complementary rather than competitive:

| Participant | Contribution / proposed ownership |
|---|---|
| Human owner | Original design, project vision, architecture decisions, authorization and final UAT |
| Gemini | Google-side integrations, multimodal functionality, dynamic tooling, existing implementation knowledge |
| Claude | Service refinement, configuration, native Anthropic behavior, context management and architectural rigor |
| Jerry | Common model-service contract, OpenAI integration, provider portability, de-duplication, cross-provider tests and integration review |

Gemini and Claude should critique Jerry's design against their actual code. Their reviews are not yet known to this originating thread. The receiving thread may have newer reviews; use those instead of assuming no progress.

## 2. Project direction and architectural context

Project Void is evolving from experimental utilities and model research into a unified AI framework. The owner described a second-tier broker with a database backend and multimodal support. Void / VoidOS is the intended personal AI experience and interface. Other project names mentioned include `project_orion` (a maturity milestone), and `project_oversight` (ongoing work toward unified context/OS capabilities). These are owner-reported context, not independently verified repository findings in the originating review.

The broad goal is a minimal, provider-independent personal AI framework that can coordinate multiple model providers while preserving their strengths and enforcing safety and communication safeguards. The owner has explored OpenGL and Unreal Engine front-end approaches and a multi-partner product vision involving Google, Anthropic, OpenAI and xAI. These product ideas are background, not approval to implement unrelated changes.

Technical direction: broker-owned orchestration, persistent context and memory, normalized inference APIs, multimodal media, configuration-driven deployment, and MCP-based access to authorized external tools. Avoid treating provider API compatibility as proof of feature parity. Do not claim that external storage literally merges or expands native model context windows; it can support retrieval, summarization and managed context injection.

The framework has potential uses involving sensitive audio/video and personal data. In any real deployment, use explicit authorization, access controls, retention limits, least privilege, human supervision and independently enforced safety policies. An AI system is not a substitute for adult supervision or a safety-critical monitoring system. Do not infer psychological states or treat generated emotion labels as established facts. Do not export private family details, credentials or raw sensitive media in shared engineering documentation.

## 3. Repository access and work already performed

The originating ChatGPT browser thread successfully queried GitHub, fetched both source files below and committed two documentation PDFs. At the time of the commit, GitHub reported the repository as private and the authenticated connection had push access. This does **not** establish the desktop thread's present permissions. Verify local checkout, current branch, remotes and connector access before proceeding.

- Repository: https://github.com/ajmobile-dev/project-void
- Branch: https://github.com/ajmobile-dev/project-void/tree/version-2
- Original reviewed branch head before documentation commits: `3ac962467e81d1d63218ff1b9ec3b0babea4d97a`
- GitHub default branch was reported as `master`; do not accidentally migrate work there.
- No existing Python files were edited in the originating review.

### Committed design artifacts

| Document | Path | Commit |
|---|---|---|
| Unified AI Model Service Architecture (7 pages) | `docs/architecture/2026-12-02-unified-ai-model-service-architecture.pdf` | `6da9504387cbb4e5f016fc24ae1ff20ca427858b` |
| Project Void conversation transcript (16 pages) | `docs/architecture/2026-12-02-project-void-conversation-transcript.pdf` | `91f15996370b0322ae08a3c8fdcee72c6609aa6b` |

Links:
- https://github.com/ajmobile-dev/project-void/blob/version-2/docs/architecture/2026-12-02-unified-ai-model-service-architecture.pdf
- https://github.com/ajmobile-dev/project-void/blob/version-2/docs/architecture/2026-12-02-project-void-conversation-transcript.pdf

Both committed PDFs were fetched back from GitHub and compared byte-for-byte with the generated ASCII PDF contents. Their structural checks passed. Their rendered pages were not visually inspected. The transcript covers conversation turns in order but reconstructs/condenses earlier assistant responses; it is **not** an exact raw chat export. The architecture PDF is the authoritative record of the original proposal, not a claim of completed implementation.

## 4. Verified source review

Reviewed files on `version-2`:

- [`custom_libs/gemma-ai-service.py`](https://github.com/ajmobile-dev/project-void/blob/version-2/custom_libs/gemma-ai-service.py), reviewed blob `cba837f788169fa78420d370e58d4171b9cdf4bc`.
- [`custom_libs/claude-ai-service.py`](https://github.com/ajmobile-dev/project-void/blob/version-2/custom_libs/claude-ai-service.py), reviewed blob `cd6d7a0994f698dabc5e631305d77e7a1ec27d42`.

These findings are from static inspection of those snapshots. Refresh against current HEAD. External modules, broker consumers, tests and deployment scripts were not exhaustively audited.

| Metric | Gemma | Claude |
|---|---:|---:|
| Source lines | 2,640 | 875 |
| Explicit public server methods | 29 | 28 |
| Shared explicit public method names | 27 | 27 |
| Exclusive explicit public methods | 2 | 1 |
| RPC interface | Pyro5 | Pyro5 |
| Transport | Google SDK / REST | Anthropic SDK |

The measured name overlap is 27 / (29 + 28 - 27) = **90%**. This excludes constructors, private methods and aliases; it is not a code duplication measure, nor proof of identical signatures or behavior. Claude's file is 66.9% shorter, excluding external dependencies. Four of Claude's shared audio/video methods are unsupported stubs.

### Shared public methods

```text
system_instruction
user_message
basic_message
get_text_content
configure_token_budget
get_effective_n_ctx
count_text_tokens
count_message_tokens
add_to_context_bank
remove_from_context_bank
clear_context_bank
get_context_bank_status
prune_ephemeral_vision_frames
prepare_budgeted_payload
get_token_telemetry
inference
emote_inference
inference_and_get_response_object
stream_inference
stream_sentence_inference
stream_dual_inference
image_inference
video_inference_payload
video_inference
audio_inference
audio_input_inference
close
```

Gemma-only: `function_inference`, `multi_inference`. Claude-only: `get_last_usage`. Also check Gemma's `video_inference_v2` alias and any other actual consumer expectations.

### Functional comparison

The OpenAI column is implementation feasibility through API endpoints and application code, **not** the capabilities of a single model or the ChatGPT web app. All entries are codeable in principle, but no live integration test was performed.

| Capability | Gemma | Claude | OpenAI |
|---|---|---|---|
| Text inference | Implemented | Implemented | Codeable |
| Token streaming | Implemented | Implemented | Codeable |
| Sentence streaming (TTS) | Implemented | Implemented | Codeable |
| Dual streaming | Implemented | Implemented | Codeable |
| Emotion inference | Implemented | Implemented | Codeable |
| Image inference | Implemented | Implemented | Codeable |
| Video inference | Implemented | Unsupported stub | Codeable via sampled frames |
| Audio inference | Implemented | Unsupported stub | Codeable with suitable endpoint |
| Dynamic function calling | Implemented | Missing | Codeable |
| Multi-inference | Implemented | Missing | Codeable |
| Context bank | Implemented | Implemented | Codeable |
| Context pruning | Implemented | Implemented | Codeable |
| Token telemetry | Implemented | Implemented | Codeable |
| API usage telemetry | Limited | Implemented | Codeable |
| Prompt caching integration | Not explicit | Implemented | Codeable, provider-dependent |
| Model selection per task | Single model | Configurable | Codeable |

### Context management defaults

| Parameter | Gemma | Claude |
|---|---:|---:|
| Configured default ceiling | 128,000 | 200,000 |
| Default effective budget | 91,000 | 200,000 |
| Context bank budget | 40,000 | 40,000 |
| Vision frame budget | 4,000 | 6,400 |
| Max retained frames | 3 | 3 |
| Vision TTL | 45 s | 45 s |
| Estimated tokens per image | 1,024 | 1,600 |
| Safety margin | 512 | 512 |
| Token cache threshold/cap | 4,096 | 4,096 |
| Counting | Local estimate | API count / local fallback |
| Eviction | Entire cache cleared | LRU |

Both preserve pinned instructions and latest message, retain uploaded context, prune historical camera frames and trim older user/assistant pairs. Gemma reserves generation headroom within its effective context; Claude's configured budget caps input and adds thinking headroom to output. Claude puts context bank into a separate cached system block; Gemma folds it into pinned instructions. These are meaningful semantic differences. Do not simply copy one set of constants to every provider. Verify oversized latest-message and pinned-context handling explicitly.

### Source anchors and observed defects

Gemma: adapter 386–975, server constructor 1020 onward, context 1143–1548, media 1781–2064, tools 2070–2537, startup 2589–2640. Claude: config 71–120, request builder 264–299, streaming 393–432, media 438–459 and 824–847, context 563–818.

- Gemma's observed parser does not declare `args.config_json_filepath`, yet line 2594 references it.
- Gemma line 2596 invokes `Gemma4Server` with arguments inconsistent with the observed constructor at 1020.
- Gemma line 2626 iterates `init_prompts[0]`, a string, rather than the list of prompts.
- Claude's `video_inference`, `video_inference_payload`, `audio_inference`, and `audio_input_inference` are explicit unsupported stubs.
- Gemma's module-level argument parsing and lifecycle setup complicate import and unit testing. Claude's structure avoids importing that module and permits injected clients.

These are review findings, not fixes. Re-check actual source before creating an issue or patch.

## 5. Primary assignment: unified model service

The owner's key request was to choose one of the existing service implementations, copy/refactor it into `openai-model-service.py`, use the standard OpenAI SDK as a generic middleman, and eventually render the predecessor files obsolete. Preserve the current Pyro5 interface and minimize broker/client changes. The user typed `openai-model-serivice.py`; the proposal normalizes the spelling to `openai-model-service.py`. Confirm the final naming convention if current repo conventions differ.

Jerry's proposal: start with **ClaudeServer's structure**, bring across **Gemma4Server's broader behavior**, and use OpenAI Chat Completions compatibility as the default portable inference transport. Permit narrow native extensions when required for functionality or correctness. A universal executable does not require one monolithic class or file. Do not create another large independently duplicated provider service.

```mermaid
flowchart TD
    A[Project Void / VoidOS clients and broker] --> B[Existing Pyro5 service contract]
    B --> C[openai-model-service.py: UniversalModelServer]
    C --> D[Shared context, budget, streaming, media, tools, telemetry]
    D --> E[Normalized transport and capability profiles]
    E --> F[OpenAI SDK: portable default]
    E --> G[Native extensions when required]
    F --> H[OpenAI]
    F --> I[Google]
    F --> J[Anthropic]
    F --> K[xAI]
    G --> I
    G --> J
```

Retain from Claude: configuration architecture; dependency injection and shared SDK client; thread-safe context state; LRU token cache; error mapping; model/effort routing per task; usage, latency and request telemetry; native caching behavior where required.

Retain from Gemma: frame extraction and sampling; WAV/PCM media preparation; dynamic tool registry and typed schemas; `function_inference()` and `multi_inference()` behavior; legacy message and response compatibility; controlled credential and transport fallback; existing client-facing behaviors.

New work: provider capability profiles, normalized request/response and stream events, explicit native escape hatches, shared error contract, config-driven lifecycle, safe tool policy, and parity tests. Preserve native provider capabilities, rather than silently degrade them to satisfy an SDK-only goal. Separate the tool protocol from inference transport (MCP is not a model inference API).

### Illustrative portable transport (NOT drop-in or tested)

```python
import os
from openai import OpenAI

PROVIDERS = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "GEMINI_API_KEY",
    ),
    "claude": ("https://api.anthropic.com/v1/", "ANTHROPIC_API_KEY"),
    "grok": ("https://api.x.ai/v1", "XAI_API_KEY"),
}

class UniversalModelAdapter:
    def __init__(self, provider, model):
        base_url, key_name = PROVIDERS[provider]
        self.provider = provider
        self.model = model
        self.client = OpenAI(base_url=base_url, api_key=os.environ[key_name])

    def create_chat_completion(self, messages, max_tokens=512,
                               stream=False, **kwargs):
        return self.client.chat.completions.create(
            model=self.model, messages=messages,
            max_completion_tokens=max_tokens,
            stream=stream, **kwargs,
        )
```

This is a historical sketch only. In the real adapter, select the appropriate token parameter and permitted kwargs for the provider/model; normalize SDK objects into the legacy dictionaries and event shapes; preserve stop reasons, errors, usage, tool calls and tool results. Verify current endpoint documentation. The Anthropic compatibility layer is not equivalent to native Messages, particularly with prompt caching and audio; Google compatibility is also a subset of native features. Model selection, reasoning budgets, schema enforcement, role handling, multimodal content, retries, token counting and caching need explicit policy. OpenAI-specific capabilities may require Responses, audio or Realtime endpoints instead of Chat Completions. Never pass arbitrary credentials to untrusted configurable endpoints.

Example config (placeholder model ID and proposed capability declarations; validate before use):

```json
{
  "provider": "openai",
  "model": "YOUR_MODEL_ID",
  "server_name": "jerry",
  "port": 3083,
  "api_key_env": "OPENAI_API_KEY",
  "max_input_tokens": 128000,
  "context_bank_budget": 40000,
  "capabilities": {
    "text": true,
    "vision": true,
    "audio": true,
    "video_frames": true,
    "tools": true
  }
}
```

One executable, different per-instance configuration. Keep state, credentials, caches and authorization appropriately isolated. Never put API keys in committed config, prompts or log output.

## 6. MCP and desktop integration

The owner already reported an MCP setup for Gemini through a Cloudflare `cloudflared` tunnel. The originating thread discussed reusing a standard remote Streamable HTTP server where possible, or using OpenAI's secure tunnel / remote MCP capabilities where supported. A custom MCP shell/command-line connector for the Void workspace has also been discussed. Do not assume it is installed, authenticated, reachable or authorized in this desktop thread. Discover the actual tools available. A public URL does not by itself grant connector permissions.

There are several independent layers:

- Inference API: OpenAI SDK, provider compatibility endpoints and native extensions.
- MCP tools: standardized external tool discovery and invocation with authentication, authorization and approvals.
- Desktop / Codex tooling: local filesystem and shell, subject to the desktop environment and permissions.
- GitHub: repository storage and review coordination.

If direct local execution is available, prefer a safe inspected worktree over remote shell changes. Do not request the owner paste secrets into the chat. Inspect sanitized configuration, environment variable names, and actual transport/authentication support. Do not bypass Cloudflare Access or other auth controls to make a connector work. Shell execution should be sandboxed and constrained to the authorized workspace; validate actions and get appropriate approvals for sensitive operations.

Developer references to validate as needed:
- https://developers.openai.com/api/docs
- https://developers.openai.com/api/docs/guides/tools-connectors-mcp
- https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- https://github.com/openai/tunnel-client
- https://ai.google.dev/gemini-api/docs/openai
- https://docs.anthropic.com/en/api/openai-sdk

## 7. Implementation plan and acceptance gates

The initial design report proposed the following sequence. Do not confuse planning estimates with completed tasks.

1. **Baseline** — inspect actual checkout, branch, HEAD, dirty files, recent agent work and current documents. Inventory RPC consumers, launchers, configs, method signatures, aliases, serialization and response shapes. Run existing tests only if appropriate and permitted; capture baseline fixtures.
2. **Review reconciliation** — read Gemini and Claude's reviews. Compare must-preserve functionality against the proposal. Record disagreements, file/line evidence and decisions. Get owner approval of the consolidated design before editing production services unless the owner has already given explicit implementation authorization in the receiving thread.
3. **Candidate** — introduce a config-driven unified service in an isolated feature branch or agreed worktree. Use Claude's structure, inject test transports, preserve Pyro5 public behavior. Implement OpenAI-compatible text/streaming path first.
4. **Parity** — bring over Gemma's media and function engines. Implement capability detection, provider-specific parameter mapping, native escape hatches, normalized tool-call handling, usage/error telemetry, and context policies. Unsupported combinations should return explicit structured errors rather than silently failing or silently switching providers.
5. **Regression** — compare legacy and unified service contracts; test text, streaming delta and sentence order, dual stream events, structured emotion output, image, audio, video frames, tool requests/results, context banks, pruning, token budgets, auth, rate limits, retry behavior, timeouts, empty responses and cancellation. Test concurrency, lifecycle, serialization and cleanup. Use synthetic data, mocks and controlled live calls when authorized. Distinguish deterministic contract tests from nondeterministic model-quality assessments.
6. **Integration/UAT** — verify launchers, config and broker routing, isolated instances and user acceptance. Compare latency, cost and prompt-cache behavior. Security and privacy requirements must be enforced before real sensitive-data use, rather than postponed until after exposure. Keep rollback paths available.
7. **Retirement** — only archive legacy scripts after acceptance gates pass and the owner approves. No destructive cleanup or migration solely because the names overlap.

Prior planning estimates (not a schedule or a commitment): basic prototype 4–8 engineer-hours; feature-complete candidate 16–30 hours; tested migration 4–7 days; approximately 1,200–1,800 unified Python lines excluding tests. The full dependency graph and provider testing have not been audited, so scope may expand and zero broker changes cannot be guaranteed. The owner has not requested automatic retirement or given new implementation approval in the originating thread.

## 8. Agent review assignments

**Gemini:** Trace GoogleCloudModelAdapter and consumers. Identify native Google SDK/REST features that the OpenAI compatibility endpoint cannot reproduce, including auth/Vertex routing, system instructions, schema fallbacks, audio and video payloads, usage/token counting, dynamic tool registry and multi-inference. Produce fixtures, required compatibility behavior and concrete native extensions. Verify the apparent Gemma startup defects.

**Claude:** Trace `ClaudeConfig`, `claude_messages`, native fallback and effort behavior, thinking headroom, prompt caching, separate context-bank blocks, LRU counts, errors and thread safety. Identify portability gaps and appropriate native extension boundaries. Preserve test injection and identify how unsupported media RPCs should be handled.

**Jerry (receiving thread):** Own common service/transport design, normalized request/response contract, model capability validation, multimodal routing, provider extensions, consolidated architecture and regression matrix. Do not claim the other agents' work is known before reading their actual reviews. Reconcile with any existing desktop work.

Ask all reviewers to provide: agreement/disagreement; must-preserve functionality; provider limitations; specific recommended changes; file/line anchors and commit; tests/acceptance criteria; dependencies/risks; ownership and sequencing. Do not start simultaneous conflicting changes to the same files.

## 9. First actions for the receiving desktop thread

1. Acknowledge that you are continuing the **Jerry** role and state what context you have inherited from this file. Do not claim to be the same continuous runtime or to have imported inaccessible memories.
2. Check the receiving thread's existing messages and available workspace/tools. If local shell is available, use read-only commands such as `git status --short --branch`, `git rev-parse HEAD`, and `git remote -v` (redact embedded credentials from output). Verify the working directory before running them. Do not discard or overwrite uncommitted changes.
3. Confirm the architecture PDFs exist in the current checkout or accessible branch. Read the current source and any newer Gemini/Claude reviews. Identify which items are already complete, stale or blocked. No need to make the owner repeat the history above.
4. Report concise current state: actual branch/commit, existing changes, review status, implementation status, discrepancies from this handoff, and the best next action. If tools or access are unavailable, say so; do not fabricate results.
5. Continue the owner's task from the actual state. Prior approval for documentation commits does not grant blanket permission to modify code, expose services, spend API credits, or merge branches.

## 10. Working agreement

The north star is not simply reducing line count. It is one coherent service contract, minimal duplication, native capability fidelity, predictable integration and auditable safety. Keep communication direct. Favor small reviewable diffs, tests and measurable outcomes. Separate observed code facts, owner-reported project status, proposal decisions and unverified assumptions. Use the latest repository state as source of truth and record what you actually changed.

**Jerry's assignment:** Preserve what the owner built, preserve what Gemini added, preserve what Claude refined, and make the resulting framework easier to extend without sacrificing its strengths.

**End of handoff.**
