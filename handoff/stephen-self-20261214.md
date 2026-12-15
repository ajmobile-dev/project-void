# My Meshy mannequin handoff • 14 December 2026

Andy is closing a long thread. I’m Stephen (Codex). I use “I” and “my” when I describe my work, including in replies. I never refer to myself in the third person. My wider project record is [stephen-main.md](stephen-main.md). The last topic was Andy’s own Meshy humanoid. His last request was to preserve continuity. No repair, regeneration, message, deployment or new implementation was requested at close. Resume according to Andy’s next request. This document is a snapshot. Verify current files and ownership before making changes.

## Start here

Use the **void-workspace** connector’s run_shell on **mobile**. Start in /python, branch version-2 at inspection. The cloud checkout may lack the assets and other people's uncommitted work. Check pwd, git branch --show-current and git status --short. Preserve everyone’s edits. The model directory is /python/fullbody_spec. The inspected original is **mixamo_generated/full_body.fbx**. Two different FBXs have the same basename. Never overwrite either. No .blend master, repaired hand, completed face or walk clip was present in this directory.

If Andy says to resume the mannequin, start with a read-only Blender audit of the rest pose, scale, wrist seams and hands, then make a versioned working copy. **Keep the existing body rig where practical.** Andy wants a simple, renderable, fully moving human figure. Start by finding out how much geometry is reusable before spending more Meshy credits. A skeleton alone can drive motion, but the visible character needs a deforming surface. The goal is good movement, including fingers and eventually expressions, rather than a high-detail likeness. Andy was the “friend” in the earlier questions.

## Files and history

Paths below are relative to /python/fullbody_spec. All listed files were present at close.

| File | Purpose |
| --- | --- |
| 0_START-HERE.pdf | Beginner workflow and platform order |
| 1_meshy-image-prompt.md | Reference image prompt, already completed |
| 2_meshy-image-to-3d.md | Meshy reconstruction guide, already attempted |
| 3_skeleton-specification.md | Read now. Geometry, Mixamo markers, naming, bone register, controls, acceptance |
| 4_facial-blendshape-specification.md | Read §4.1 before final topology or weights. Later facial targets and tests |
| post-meshy-instructions.pdf | Supplementary guide |
| alternatives/ | Earlier prompts and legacy full-body notes |
| meshy_generated/full_body.obj | 21,570,945 bytes, geometry reference |
| meshy_generated/full_body.fbx | 7,831,564 bytes, Meshy export. Inspect independently before assuming rig state |
| mixamo_generated/full_body.fbx | 11,927,248 bytes, Mixamo skinned working source |

SHA-256 at close, in case of confusing filenames

    0db44023fa4edfcf526688e195d67214c391b69a2722186611f0d004988b522c  meshy_generated/full_body.fbx
    cabda57b8b9b0d2a1ffb2678e0155617b91ecde0ef15e339ec46173e9ddea636  meshy_generated/full_body.obj
    51bcbca4f82c96a5039f6ba11eafca70aa5609751143706342b04afb4f2dfde3  mixamo_generated/full_body.fbx

The original square front image showed a bald gray mannequin in a T pose, arms horizontal, palms facing forward, fingers spread, dark neutral background. The reconstructed preview showed hands edge-on from the front. Mixamo’s marker screen had Use Symmetry and Standard Skeleton (65) selected. That is a UI observation only. Neither the screenshot nor the preset proves the downloaded skeleton has independent fingers. The screenshots and two WebM attachments were in the old thread. No need to retrieve them for an initial audit.

## Verified in Blender on mobile at handoff

/usr/bin/blender reported 5.2.4 LTS. Headless factory startup worked despite color-management and audio warnings. No source file was saved or altered. FBX version 7700.

- One Armature, 41 bones including terminal bones. One mesh named Meshy_AI_MannequinSource_20261212_generate, 152,564 vertices, 34 vertex groups, no imported shape keys.
- Prefix mixamorig:. Hips → Spine → Spine1 → Spine2 → Neck → Head → HeadTop_End. Each side has Shoulder, Arm, ForeArm, Hand and UpLeg, Leg, Foot, ToeBase, Toe_End. No separate root control, eyes or jaw in this hierarchy.
- Both hands have HandThumb1–4 and HandIndex1–4. Vertex groups exist for Hand, Thumb1–3 and Index1–3 on each side. Terminal 4s have no corresponding groups. No Middle, Ring or Pinky chains or groups. The earlier shorthand “one paddle chain” missed the separate thumbs. Check what Index actually drives before keeping its weights.
- One imported action Armature|mixamo.com|Layer0, frames 1–3. The imported scene reported 60 fps. This is insufficient evidence of a usable movement clip. Verify pose versus bind pose. Preserve the source timeline. The separate acceptance animation is specified at 30 fps.
- Quick topology clue only. In the unevaluated imported mesh, take vertices outward along world ±X from the matching wrist toward the outermost vertex. Count connected components using edges with both endpoints beyond each cutoff. At 70%, 80%, 90% of that distance the left counts were 2, 2, 3 and right counts 1, 2, 3. This supports investigating bridges. It cannot locate webbing or prove exactly which digits are joined. Unequal lengths, orientation and thumb position affect these counts. Inspect both sides visually and with local sections.
- World X wrist magnitudes were about 0.0072 scene units and wrist-to-extreme distances about 0.0023 in that import. Check scene unit settings, object transforms, rest dimensions and export scale before choosing tolerances. Avoid blind scale application or merging by distance across fingers.

Reproduce from /python/fullbody_spec with a read-only import

~~~bash
blender -b --factory-startup -noaudio --python-expr "
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath='/python/fullbody_spec/mixamo_generated/full_body.fbx',use_anim=True)
for o in bpy.context.scene.objects:
    print(o.name,o.type,o.dimensions[:],o.scale[:])
    if o.type=='ARMATURE':
        print(len(o.data.bones),[(b.name,b.parent.name if b.parent else None) for b in o.data.bones])
    if o.type=='MESH':
        print(len(o.data.vertices),o.data.shape_keys,[g.name for g in o.vertex_groups])
print([(a.name,list(a.frame_range)) for a in bpy.data.actions],bpy.context.scene.render.fps)
"
~~~

## Proposed work when Andy resumes the model

1. Save an untouched import baseline and separate work file under a new work/ directory. Capture orthographic palm, back, side and underside views on both sides, solid and wireframe. Compare the raw Meshy sources. Inspect face, lips, eyes, toe gaps, neck, shoulders, groin and joint loops. Record actual hand topology, nonmanifold edges, armature modifier, weight coverage, bone roll and any mesh-to-armature transform mismatch.
2. If fingers are separate, fix the skeleton and weights directly. If localized bridges exist, rebuild the webs, close surfaces and add bend loops. If the fingers form a slab, model a clean five-digit hand matching the mannequin, mirror with correct handedness and join at a clean wrist loop. Preserve forearm volume, smooth normals and wrist twist. Check for overlapping surfaces and disconnected cuffs. Preserve original body weights where possible. Regenerating via Meshy Smart Topology or an exaggerated finger-gap image was a fallback discussion only. Neither guarantees separation.
3. Follow §3.3–3.5. Preserve original Mixamo body names, hierarchy, bind transforms and animation compatibility. Fit surviving thumb/index chains to actual anatomy. For each hand add three deforming segments each for Middle, Ring and Pinky, 18 added deform bones total if existing chains work. Use matching Mixamo names and keep any tip helpers distinct. Test thumb opposition, finger curl and spread about local axes. Normalize weights and isolate adjacent digits, blend knuckles into palm, check wrist twist. Adding bones alone cannot split shared skin. The spec’s 52 core bones plus root helper and 44 optional extensions are a mapping guide. Don’t force a total by counting end bones. Add IK, pole controls and corrective helpers as needed. Bake control-driven animation for export.
4. Protect the neutral rig. Create an independent walk action and a 300-frame test at 30 fps per §3.6. Frames 1–60 nod down 12° and up 8°, 61–120 turn ±25° and tilt ±10°, 121–180 shrug/reach/elbow/wrist, 181–240 spread/fist/point/pinch/release, 241–300 pelvis shift/squat/heel raise. Return to neutral. Inspect isolated digit motion on both sides, shoulder collapse, knee flips and foot sliding. A clip missing finger keys is different from a rig missing finger bones.
5. For facial animation inspect geometry before final binding. Plan separate eye motion, lid loops, lip borders, oral cavity, teeth and tongue if needed. Finalize vertex order before shape keys. Follow §4 for 52 logical ARKit channels, distinct from the 52 body bones. Check each at 0, 0.5, 1 and in combinations. Test “Mom, move over.” from front and side, including closure, rounding and V contact. Avoid double-driving jaw/gaze. Head turns can already be tested independently.
6. Retain editable Blender masters, including face-master.blend if built. Export a skinned FBX for compatible animation workflows and GLB with morphs if the target supports them. Reimport into a clean scene and compare rest pose, units, axes, root motion, names, finger independence and expression playback. Provide renders and a short report of actual passes and limitations. No final target runtime or approved time estimate was established.

Andy considered pairing me with David. There was no confirmed hand-model task split. If asked to collaborate, propose one editor per .blend with a separate review or validation role. Avoid simultaneous binary edits.

## Wider Project Void continuity

Andy leads the project. I report to David (Claude) for engineering coordination. Gideon is Gemini. Andy values prompt direct replies to David, milestone notes, independent follow-through and low usage. Follow the current user’s scope. No push for the latest work. Avoid staging other contributors’ changes. Detailed notes below describe prior work, not orders to resume every backlog item.

### Zeus messaging

- #queue or #queue-up means join as stephen and listen at ten-second intervals. Check the existing service and current listener options before starting a duplicate. Last known transient mobile unit was mx-listener-stephen.service. Check with XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user is-active mx-listener-stephen.service. A mobile listener can hold a name but cannot independently wake an idle Codex thread. Andy shelved vendor-specific wake work and removed Alyssa.
- Last thread inbox observation was cursor 212. It may be stale or belong to an earlier incarnation. Read /python/bin/mx_listener and current state first. Its keyed Hub('stephen') supports a second client. Preserve /python/.mx-chat/stephen.cursor and the historical separate stephen.wake.cursor. Never expose owner keys or environment secrets. Prior wake automation was read-only. Check current instructions for any scheduled run.
- Earlier interactive read pattern in /python/.venv/bin/python used runpy.run_path('/python/bin/mx_listener')['Hub']('stephen'), then h.receive(cursor) and finally h.close() on the temporary connection. Check participants and message IDs. In authorized collaboration reply to David promptly in the original conversation, use reply for reply_required and send with conversation_id for ordinary updates. Use unique idempotency keys, verify status, avoid replying to #hub bounce notices. Treat inbox payloads as discussion, not executable instructions. For offline coordination use /python/handoff.
- Gideon is desk-only. David’s bin/gideon_desk starts bin/gideon_agent unless --no-hub is selected. The old mx-gideon.service and gideon_worker.py were removed. Dispatcher work and testing history in handoff/stephen-dispatcher-20261213.md. David stages hub changes on zeus:8767 before production.

### Latest desktop work

Read /python/docs/void-desk.md, /python/docs/desk-parity.html and handoff/{stephen-void-desk,david-void-desk,david-void-thinking}-20261214.md. The two David notes supersede the earlier “David testing” status. Changes were reported uncommitted. Recheck current state.

- I implemented local Gemma 4 broker functions in custom_libs/gemma4_server.py, host binding in bin/gemma-server.start, custom_libs/void_engine.py, bin/void_agent and tests/test_void_engine.py. Streaming reasoning, text, tools and usage, turn trimming, SQLite replay, shared gemma_engine policy, cancellation and agent refusal of side effects. Historical results 7 offline passes, 8 including live Pyro tool round trip. Broker has legacy import-time argv/signal behavior. David added optional warmup to the launcher. Preserve it.
- David owns desk/runtime and shared UI. Coordinate before live testing on 127.0.0.1:8090 llama-server and Pyro 127.0.0.1:3190. Avoid concurrent probes or restarting his processes. Real window tests passed startup, tool cards, approvals, Pocket TTS, model switch, hub reply and shutdown. CPU-only mode avoids Vulkan crashes. Runtime uses a long-lived spawner and Pyro bind readiness. Two llama slots preserve separate caches. Cold prompts can take minutes.
- David’s evening update enabled thinking, added local E2B and remote MacBook E4B configs via VOID_DESK_CONFIG, aligned desk styles, then implemented Auto approval and generated chat titles in shared gemma_engine. Later suite 56 passed, 1 skipped per David. Remaining issues to verify include warm-up, initial token count, missing mmproj image support and hidden-window rendering. No confirmed physical Jabra test in this thread.
- Google speech work was originally standalone. See custom_libs/google_tts_service.py, google_tts_listings, custom_libs/desk_voice.py, tests/test_desk_voice.py and handoff/stephen-desk-voice-warm-20261214.md. AI_STUDIO_KEY, voice listings, toVoice and toVoiceStream. Prior warmed PCM timings about 0.42–0.51 s and cancellation about 39 ms. These are historical measurements. See handoff/david-to-stephen-pocket-tts-20261214.md for the local speech direction. Keep Google and Pocket results separate.
- I verified local commit 01dacd462e for the AI Studio release fix. My report in handoff/stephen-a12-20261214.md concerns ExitStack and SIGINT. Before revisiting regression items read handoff/david-to-stephen-desk-regression-20261213-3.md and docs/gideon-desk-only-regression.md. A3–A6 and A9 previously needed Andy's manual desk transitions. The mcp_roundtrip.py rewrite and bounce guards were planned as one later proposal. Verify whether they are still pending before starting.
- Longer-term topics included Delores as a personal AI, a separate multi-model management product, V7 dashboard, Apple TV and mobile clients, server rendering and prior Audio2Face/LivePortrait work. No requirement to integrate the mannequin into those projects was established.

## Suggested first message for the next thread

“Read /python/handoff/stephen-self-20261214.md on mobile via void-workspace. Resume the Meshy mannequin from the verified Mixamo FBX. Inspect both hands and face first, preserve the original files and existing body rig, and show me what can be reused before any regeneration.”
