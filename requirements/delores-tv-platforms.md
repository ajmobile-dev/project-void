# Delores on TV and mobile

Project Void • Research bookmark • 12 December 2026 • Proposed direction, open to revision

Andy favors dedicated apps. Start frontend development now. Continue broker validation and load testing in parallel. Evaluate MCP for tools. No device, framework, or public store launch has been selected.

## First demonstration

Use the development Apple TV 4K for the living-room experience and a Samsung Tizen web prototype to expose hardware limits early. Keep the living-room 4K on a stable build. Use Apple TV HD for the lower performance tier, NVIDIA Shield for Android TV, and a Raspberry Pi or paired phone for optional voice input. The Pi models and Samsung model code are unknown.

A person opens Delores, pairs the display, speaks through a phone, sees the reply captioned, hears speech with synchronized mouth movement, interrupts with the remote, and resumes after sleep without replaying an old reply. Build that sequence with a recorded response first. Then switch the data source to the broker. Keep room-to-room transfer explicit until privacy and session ownership are tested.

## What we can reuse

The mobile version-2 dashboard loads smooth_head_onyx_black.glb by default, with model overrides possible. The file inspected was 57,176,796 bytes with 1,593,654 indexed triangles and zero embedded morph targets. The dashboard uses FaceKit or a Vulkan renderer, MeshyAnimator, and a speech solver. BrokerChat calls voice.speak locally. A broker text stream alone therefore leaves speech and animation work for the client or a shared service.

- Trace FaceKit's deformation data before converting assets. Export a reduced mesh and matching facial shapes together. Retain the source mesh. Verify lip closure, eyelids and gaze against desktop frames before optimizing texture quality.
- Replay the same short speech clip and timed expression weights on each device. Include jawOpen, mouthClose, blink, head pose and captions. Schedule against the audio playback clock and drop late animation frames. Avoid transmitting vertex buffers.
- Try 25k and 75k triangle variants at 720p internal resolution and a 30 fps target first. These are proposed experiments. Compare memory, frame time, visual quality and lip synchronization on hardware. Keep a streamed video option for weak devices if latency and server cost are acceptable.
- Project references on mobile include bin/v7_dashboard (MESH_PATH, BrokerChat, VoicePlayer), custom_libs/facekit/engine/meshy_animation.py and meshy_visemes.py.

## Samsung Smart TV development

**Feasibility** — A signed Tizen TV web app is a practical prototype. Samsung lists WebGL, WebSocket and Web Audio. The [engine matrix](https://developer.samsung.com/smarttv/develop/specifications/web-engine-specifications.html) lists Chromium M130 on Tizen 10.0 (2026) and M120 on Tizen 9.0 (2025). Check the actual installed OS, firmware and model code. WebGL availability alone says little about shader limits, sustained frame rate or WebGL 2.

1. Install Tizen Studio with the TV extension and Samsung certificate extension. Create a TV web project with a local HTML canvas, JavaScript and bundled assets. Set network access in config.xml to the intended gateway. Verify certificate trust for secure WebSockets on the TV.
2. Follow Samsung's [TV device guide](https://developer.samsung.com/smarttv/develop/getting-started/using-sdk/tv-device.html). Enable developer mode on the target, set the development machine IP, restart the TV and connect Device Manager on the same LAN.
3. Create a [Samsung TV certificate profile](https://developer.samsung.com/smarttv/develop/getting-started/setting-up-sdk/creating-certificates.html), register the test TV's DUID with the distributor certificate and permit app installation. Back up the author certificate privately. Build and install the signed .wgt for testing. Public distribution goes through [TV Seller Office](https://seller.samsungapps.com/tv/portal/main).
4. Probe webgl2, then webgl. Check texture size, vertex precision, available attributes, audio startup and context restoration. Verify that the chosen graphics library supports the fallback. Test a speaking face on a physical TV before setting a minimum supported year.
5. Support [remote navigation](https://developer.samsung.com/smarttv/develop/guides/user-interaction/remote-control.html) with arrows, Select and Back. Provide captions, interrupt, mute, pairing and disconnect. Pause on hide, release audio and reconnect on resume. Assume foreground operation. Do not promise an overlay on HDMI or other apps.
6. Treat TV microphone support as unverified. Samsung's basic getUserMedia listing does not establish access to the remote microphone or continuous listening. Start with phone push-to-talk. Test microphone permissions, echo, mute and capture indicators separately.

## Vendor catalog

Identify the OS by model, year and region. TCL, Hisense, Philips, Panasonic and other manufacturers ship different platforms. Links point to public vendor starting points. Priorities are engineering judgments. Partner access and store acceptance require separate confirmation.

| Family and examples | App route | Delores fit and next check |
|---|---|---|
| [Apple TV](https://developer.apple.com/tvos/) 4K and HD | Xcode, Swift, tvOS, Metal | First native client. Share rendering and audio code with iPhone where practical. Test on HD and 4K separately. Apple TV apps on other TVs do not confer tvOS support. |
| Samsung Smart TV, Smart Monitor | Tizen TV web package | First integrated-TV experiment. Verify on an actual target model using the steps above. |
| [LG webOS TV](https://webostv.developer.lge.com/develop/specifications/web-api-and-web-engine) and webOS Hub licensees | Web app, webOS CLI and Developer Mode, IPK | Reuse the Samsung canvas experiment. Adapt packaging, remote handling, suspend and engine differences. |
| [Android TV / Google TV](https://developer.android.com/training/tv/start) including Shield, Google TV Streamer, Sony Bravia, selected TCL, Hisense, Philips, Xiaomi and onn. | Android Studio, Kotlin, TV launcher and D-pad support, OpenGL ES or Vulkan | Shield is the reference. Share code with Android phones. Test low-memory TVs separately. |
| [Google Cast](https://developers.google.com/cast/docs/web_receiver) and Apple AirPlay | Sender and receiver or screen mirroring | Quick companion display option. Measure delay and whether phone ownership fits the use case. |
| [Amazon Fire TV](https://developer.amazon.com/docs/device-specs/device-specifications-fire-tv-streaming-media-player.html) on Fire OS, including selected TVs and sticks | Android-derived Fire OS with Amazon distribution | Reuse Android code after removing Google service dependencies. Check exact SKU. |
| [Amazon Vega OS](https://developer.amazon.com/vega) Fire TV devices | Vega SDK and React Native tooling | Separate port. Verify native graphics extensions and audio timing before estimating reuse. |
| [Roku](https://developer.roku.com/) players and Roku TVs including selected TCL and Hisense | BrightScript and SceneGraph | Consider a video client with simple controls. Validate playback latency and channel eligibility. Documentation access was blocked during this review. |
| [VIZIO](https://developer.vizio.com/) SmartCast / VIZIO OS | Developer portal and platform onboarding | Check app eligibility and web graphics capabilities before investing. |
| [Hisense VIDAA / V](https://www.vidaa.com/) and selected Toshiba models | Platform partner channel | Confirm target region, SDK access and graphics support. |
| [Titan OS](https://www.titanos.tv/) on selected Philips and other European TVs | Commercial onboarding | Investigate web reuse after access is confirmed. |
| [Xumo TV and Stream Box](https://www.xumo.com/), Comcast Xfinity and Sky devices | Operator-specific app programs, some based on [RDK](https://www.rdkcentral.com/) | Check each operator's interactive app policy. A shared foundation does not guarantee deployment rights. |
| Huawei HarmonyOS smart screens and regional Xiaomi, Skyworth and TCL systems | Regional stores and OEM SDKs | Verify country, OS and individual partner requirements. Treat as unverified until a target market is chosen. |
| [Microsoft Xbox](https://learn.microsoft.com/en-us/windows/uwp/xbox-apps/devkit-activation) One and Series X/S | Developer Mode, UWP and Direct3D prototype | First console to investigate. Test controller navigation, resource limits and audio. Retail publication has separate requirements. |
| [Sony PlayStation](https://partners.playstation.net/) PS4 and PS5 | PlayStation Partners | Establish eligibility for a non-game assistant before planning a native port. Bravia TV development is separate. |
| [Nintendo Switch and Switch 2](https://developer.nintendo.com/register) | Nintendo Developer Portal and platform-specific authorization | Confirm current hardware access and non-game eligibility. Defer pending approval. |
| [Valve Steam Deck](https://partner.steamgames.com/steamdeck), docked Linux and Windows handhelds | Local desktop app with controller support | Useful for reusing desktop graphics code. Steam distribution and compatibility review are separate. |
| Raspberry Pi with HDMI, Linux mini PCs | Linux kiosk or native client | Inventory exact boards and graphics drivers. Useful as microphone endpoints even if local 3D is too expensive. |

## Frontend and backend boundary

Proposed interface for parallel development. These messages have not been verified as existing broker features.

| Flow | Minimum information |
|---|---|
| Pair and reconnect | Revocable device identity, session ID, display capabilities and last acknowledged sequence |
| User input | Turn ID, typed text or explicitly enabled microphone stream, stop or cancel |
| Reply | Turn ID, ordered text deltas, caption timing, audio format, audio chunks and time-stamped expression weights |
| Playback | Active speaker device, position, interruption and completion. Discard superseded turn IDs. |
| Tool activity | Safe status, structured result card, any required confirmation and errors |

Keep model routing, tool credentials, authorization and audit on the workstation. MCP can expose tool implementations behind that boundary. Use a broker adapter to coordinate speech and animation once per speaking session. Give TV clients only the data they need. A paired display should not inherit the workstation's browser session or tool privileges.

**Backend work in parallel** — Run one active speaker, then multiple displays following one session, then simultaneous independent sessions. Record first audible response p50/p95, playback underruns, lip timing drift, cancellation delay, reconnect correctness, queue depth, GPU memory and tool timeouts. Include dropped connections, a slow TV, interrupted tool calls and duplicate delivery. Confirm that switching rooms neither repeats a tool call nor leaks a private reply to another display.

**Next decision** — Compare local rendering with a streamed version of the same clip on the development 4K, Shield and a physical Samsung. Choose by measured quality, latency and backend cost. No hardware benchmarks or store approvals are implied by this catalog.
