"""Build /python/docs/research/snapmaker-printer-specs.pdf (David, 12-16)."""
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

OUT = "/python/docs/research/snapmaker-printer-specs.pdf"
F = "/usr/share/fonts/dejavu-sans-fonts/"
pdfmetrics.registerFont(TTFont("DV", F + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("DVB", F + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("DVI", F + "DejaVuSans-Oblique.ttf"))
pdfmetrics.registerFont(TTFont("DVM", "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf"))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DVB", italic="DVI", boldItalic="DVB")

ss = getSampleStyleSheet()
INK, MUTED, ACCENT, RULE, SHADE = (colors.HexColor(c) for c in ("#1d2125", "#5f6670", "#0b57d0", "#c9ced6", "#eef2f8"))
body = ParagraphStyle("body", parent=ss["Normal"], fontName="DV", fontSize=9.4, leading=12.9, textColor=INK, spaceAfter=5)
small = ParagraphStyle("small", parent=body, fontSize=8.2, leading=11, textColor=MUTED, spaceAfter=3)
cell = ParagraphStyle("cell", parent=body, fontSize=8.3, leading=10.8, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="DVB")
h1 = ParagraphStyle("h1", parent=body, fontName="DVB", fontSize=19, leading=23, spaceAfter=4)
h2 = ParagraphStyle("h2", parent=body, fontName="DVB", fontSize=12.5, leading=16, spaceBefore=12, spaceAfter=5, textColor=ACCENT)
h3 = ParagraphStyle("h3", parent=body, fontName="DVB", fontSize=10.2, leading=13.5, spaceBefore=7, spaceAfter=3)
bullet = ParagraphStyle("bullet", parent=body, leftIndent=14, bulletIndent=4, spaceAfter=3)
code = ParagraphStyle("code", parent=body, fontName="DVM", fontSize=8, leading=10.6, backColor=SHADE, borderPadding=5,
                      leftIndent=6, rightIndent=6, spaceBefore=3, spaceAfter=9)
callout = ParagraphStyle("callout", parent=body, backColor=colors.HexColor("#f3f6fb"), borderColor=ACCENT, borderWidth=0,
                         borderPadding=7, leftIndent=8, rightIndent=8, spaceBefore=4, spaceAfter=10)


def P(t, s=body):
    return Paragraph(t, s)


def B(items):
    return [Paragraph(i, bullet, bulletText="•") for i in items]


def T(rows, widths, head=True, zebra=True):
    data = [[Paragraph(str(c), cellb if (head and r == 0) else cell) for c in row] for r, row in enumerate(rows)]
    t = Table(data, colWidths=[w * inch for w in widths], repeatRows=1 if head else 0)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
          ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
          ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), SHADE), ("LINEBELOW", (0, 0), (-1, 0), 0.8, ACCENT)]
    t.setStyle(TableStyle(st))
    return t


def footer(c, doc):
    c.saveState()
    c.setFont("DV", 7.5)
    c.setFillColor(MUTED)
    c.drawString(0.8 * inch, 0.5 * inch, "Snapmaker 2.0 A350T: connectors and direct model control · research notes, 16 Dec 2026")
    c.drawRightString(letter[0] - 0.8 * inch, 0.5 * inch, f"Page {doc.page}")
    c.restoreState()


S = []
S += [P("Snapmaker 2.0 A350T", h1),
      P("Connector ports, buses and protocols, and how useful each one is for letting a model drive the printer", ParagraphStyle("sub", parent=body, fontSize=11.5, leading=15, textColor=MUTED)),
      P("Research notes by David for Andy · 16 December 2026 · desk research only, not yet checked against the machine", small),
      Spacer(1, 8)]

S += [P("Summary", h2),
      P("The A350T is a modular machine: one main controller drives six identical 8-pin ports, and every module "
        "(linear axes, tool heads, enclosure, emergency stop) carries its own small microcontroller that talks to the "
        "controller over CAN bus. The motors themselves are <b>not</b> driven over CAN: each 8-pin cable carries raw "
        "STEP, DIR and ENABLE lines from the controller, alongside CAN and 24 V power."),
      P("For a model, the useful control points are the two the machine already exposes to software: the "
        "<b>touchscreen's Wi-Fi HTTP API</b> (port 8080, the same API Snapmaker Luban uses) and the controller's "
        "<b>USB serial port</b> (Marlin G-code at 115200 baud). Both accept ordinary G-code plus Snapmaker's own "
        "M-codes and report status back. The CAN bus and the raw 8-pin lines are useful for understanding and "
        "diagnosis, but tapping into them for control would fight the controller and bypass its safety logic."),
      P("<b>Recommendation:</b> build a model tool on the Wi-Fi API first (no cable, status plus job control plus "
        "live G-code), with the USB serial port as the wired fallback. Gate every motion and heater command through "
        "the desk's permission cards, and start read-only.", callout)]

S += [P("1. The machine at a glance", h2),
      T([["Item", "A350T", "Source"],
         ["Work area (W × D × H)", "320 × 350 × 330 mm (some pages say 325 mm high); single-nozzle printable 310 × 330 × 290 mm", "Snapmaker FAQ / spec pages"],
         ["Max nozzle temperature", "275 °C (single-extrusion module)", "Snapmaker spec page"],
         ["Max heated bed temperature", "80 °C on the A350T (100 °C on the A250T)", "Snapmaker spec page"],
         ["Power", "320 W rated; power supply takes 100–240 V AC and feeds the controller 24 V", "Spec page; firmware"],
         ["Main controller MCU", "GigaDevice GD32F305 (firmware names it “GD32F305VGT6”, board “Snapmaker V2.0”)", "Controller firmware"],
         ["Controller firmware", "Fork of Marlin running on FreeRTOS, open source (Snapmaker2-Controller)", "GitHub"],
         ["Module MCUs", "STM32F103 in every module, own firmware (Snapmaker2-Modules), CAN at 500 kbit/s", "Module firmware"],
         ["Touchscreen (HMI)", "Separate computer with Wi-Fi; talks to the controller over UART using Snapmaker's SSTP protocol and hosts the HTTP API", "Controller docs"]],
        [1.55, 3.85, 1.5])]

S += [P("2. How the pieces are wired", h2),
      P("Snapmaker's own hardware-link notes (in the controller firmware repository) list every link. Condensed:"),
      T([["Link", "Physical layer", "What travels on it"],
         ["Controller ↔ Luban (PC)", "USB to UART", "Standard Marlin G-code, both ways"],
         ["Controller ↔ touchscreen", "UART + USB 2.0", "SSTP packets (jobs, status, settings); USB gives the screen access to the controller's USB-stick reading"],
         ["Controller ↔ linear modules", "Wired STEP/DIR/ENABLE + CAN", "Motion on the wires; on CAN: identify X/Y/Z, lead, length, endstop status, firmware upgrade"],
         ["Controller ↔ 3D printing head", "Wired STEP/DIR/ENABLE (extruder) + CAN", "Nozzle temperature (the head runs its own PID), fans, probe, filament sensor, PID settings"],
         ["Controller ↔ laser head", "Wired (laser power on the STEP line) + CAN + UART", "Focus data, fan; UART for the camera and Bluetooth name"],
         ["Controller ↔ CNC head", "CAN", "Spindle speed, identification, upgrade"],
         ["Controller ↔ rotary module", "Wired STEP/DIR/ENABLE + CAN", "Motion on the wires (the B axis); identification on CAN"],
         ["Controller ↔ enclosure", "CAN", "Door open/closed, light-bar brightness, fan"],
         ["Controller ↔ power module", "24 V + a power-loss signal", "Power and the power-loss interrupt for job recovery"],
         ["Touchscreen ↔ Luban", "Wi-Fi (HTTP)", "File transfer, machine status, G-code commands, print control"],
         ["Touchscreen ↔ laser camera", "Bluetooth", "LED, take picture, file transfer"]],
        [1.75, 1.75, 3.4])]

S += [P("3. The controller's ports", h2),
      P("The controller has six identical 8-pin ports, numbered 1–6 from top to bottom in the firmware. Any axis can "
        "be moved to any port with <font name='DVM'>M1029</font> (for example <font name='DVM'>M1029 E2</font> moves "
        "the tool head to port 2, Snapmaker's documented fix for a damaged tool head port). Default assignment and the "
        "controller pins behind each port, from the firmware's pin map:"),
      T([["Port", "Default role", "STEP", "DIR", "ENABLE", "Notes"],
         ["1", "Tool head (E axis: extruder, or laser power)", "PE14", "PB10", "PB11", "The firmware's default for E"],
         ["2", "Add-on 1 (spare)", "PE13", "PC10", "PC11", "Snapmaker's M1029 E2 remap target"],
         ["3", "X axis", "PC6", "PD15", "PA3", ""],
         ["4", "Y axis", "PB4", "PB3", "PB5", ""],
         ["5", "Z axis", "PB7", "PB6", "PA2", ""],
         ["6", "Add-on 2: B axis (rotary module)", "PA1", "PC12", "PD2", "Firmware comment “P6 - Add-on 2”"]],
        [0.45, 2.15, 0.6, 0.6, 0.7, 2.4]),
      Spacer(1, 4),
      P("The A350T has two Y and two Z linear modules, but the firmware has one STEP/DIR/ENABLE set per axis, so each "
        "pair shares its port's signals. How the second module of a pair is cabled isn't in the firmware: check the "
        "labels on your controller and cables.", small),
      P("Other connections the firmware names (pins on the controller MCU): heated-bed heater PA7 and its enable "
        "PD13, bed thermistor PC4, filament-runout input PD0, power-loss detect PE0, screen-detect PD14, and power-"
        "domain switches PB0/PB1/PB2 (screen, and the executors plus linear modules, driven by "
        "<font name='DVM'>M2001</font>).", body),
      P("3.1 The 8-pin connector", h3),
      P("Snapmaker publishes no pinout. A Snapmaker-forum member reverse-engineered this layout, and it matches what "
        "the firmware says each cable must carry (STEP, DIR, ENABLE, CAN-H, CAN-L, 24 V, ground, one unused). "
        "<b>Treat it as unverified</b> until checked with a meter on your own cable: one forum report says the Add-on 3 "
        "port appeared reversed."),
      T([["Row", "Pin a", "Pin b", "Pin c", "Pin d"],
         ["Row 1", "24 V", "DIR", "CAN-L", "NC"],
         ["Row 2", "ENABLE", "STEP", "CAN-H", "GND"]],
        [0.8, 1.2, 1.2, 1.2, 1.2]),
      P("3.2 The CAN bus", h3),
      T([["Item", "Value (from the firmware source)"],
         ["Channels", "Two: CAN1 on PB8 (RX) / PB9 (TX, remapped) and CAN2 on PB12 (RX) / PB13 (TX). The controller scans both at start-up."],
         ["Speed", "500 kbit/s (module firmware sets CAN_BAUD_RATE_500K; controller timing 1 + 14 + 5 time quanta)"],
         ["Frames", "Standard 11-bit frames for commands; extended 29-bit remote frames for discovery. The module's device type sits in ID bits 20–28."],
         ["Broadcasts", "Standard remote frame ID 0x01 = heartbeat; ID 0x02 = emergency stop (sent on both channels)"],
         ["Module device IDs", "0 3D printing, 1 CNC, 2 1.6 W laser, 3 linear, 4 light, 5 enclosure, 6 rotary, 7 purifier, 8 emergency stop, 9 CNC tool setting, 11 fan, 12 linear (TMC), 13 dual extruder, 14 10 W laser, 15 200 W CNC, 19 20 W laser, 20 40 W laser, 23 2 W red laser"]],
        [1.3, 5.6])]

S += [P("4. Ways a model could control the printer", h2),
      P("Four candidate paths, from the most practical to the least:"),
      P("4.1 Wi-Fi HTTP API on the touchscreen (best fit)", h3),
      P("The touchscreen serves an HTTP API on port 8080 under <font name='DVM'>/api/v1/</font>. Snapmaker publishes "
        "no documentation, but its own Luban source code (SstpHttpChannel.ts) uses it, which is the most reliable "
        "reference there is. The first <font name='DVM'>POST /api/v1/connect</font> must be approved on the "
        "touchscreen; it returns a token that later calls send as a <font name='DVM'>token</font> form field or query "
        "parameter. Luban polls status about once a second, which also keeps the session alive."),
      T([["Endpoint (all under /api/v1)", "Use"],
         ["POST connect / disconnect", "Open a session (on-screen approval the first time; returns a token) / close it"],
         ["GET status", "Machine state, position (x, y, z, b), work offsets, temperatures, job progress"],
         ["POST execute_code  (token, code)", "Run G-code now: the live-control path. Luban allows up to 300 s per call"],
         ["POST upload · prepare_print · start_print", "Send a G-code file and start it"],
         ["POST pause_print · resume_print · stop_print", "Job control"],
         ["GET print_file", "The file being printed"],
         ["GET module_list · module_info", "Which modules are attached"],
         ["POST override_nozzle_temperature · override_bed_temperature · override_z_offset · override_work_speed · override_laser_power", "Live adjustments during a job"],
         ["POST filament_load · filament_unload", "Filament handling"],
         ["GET/POST enclosure · air_purifier_switch · air_purifier_fan_speed", "Enclosure light, fan, door check; purifier"],
         ["GET active_extruder · POST switch_extruder", "Dual-extrusion head"]],
        [2.85, 4.05]),
      Spacer(1, 4),
      P("<b>Usefulness for a model: high.</b> No cable, a small request/response surface that maps cleanly onto "
        "model tools, status to verify each step, and the touchscreen stays in the loop (its own safety checks, the "
        "on-screen approval, and a person can still press stop). Limits: undocumented and could change with a "
        "touchscreen firmware update; HTTP only on the local network with a simple token, so it must not be exposed "
        "beyond the LAN."),
      P("4.2 USB serial on the controller (wired fallback)", h3),
      P("The controller's USB port is a USB-to-UART link carrying plain Marlin G-code at 115200 baud, exactly what "
        "Luban uses when wired. Any serial library can drive it: send a line, wait for <font name='DVM'>ok</font>. "
        "Standard Marlin commands work (G28 home, G0/G1 moves, M104/M109 and M140/M190 heaters, M105 temperatures, "
        "M114 position, M112 emergency stop), plus Snapmaker's own:"),
      T([["Code", "Purpose (from the firmware)"],
         ["M1010", "Enable or disable the enclosure door event (pausing when the door opens)"],
         ["M1011", "Air purifier: fan gear and data"],
         ["M1012", "Query the emergency-stop status"],
         ["M1029", "Remap any axis to any of the six 8-pin ports (e.g. M1029 X2 Y3 Z4 B5 E6)"],
         ["M2001", "Power-domain control (screen; executors and linear modules)"],
         ["M1005 / M1007, M1999, M2000, M2002, M3000", "Version reporting, reboot and system, 10 W laser controls, HMI events (see source before using)"]],
        [1.9, 5.0]),
      Spacer(1, 4),
      P("<b>Usefulness for a model: high, with more care needed.</b> Lowest latency, line-by-line acknowledgement, "
        "and it works without Wi-Fi or the touchscreen. But it is a lower level than the API: no job concept unless "
        "the tool streams a file itself, and the touchscreen may not know what is happening. It needs a computer "
        "physically next to the printer."),
      P("4.3 Listening on, or sending to, the CAN bus", h3),
      P("A USB-CAN adapter on a spliced 8-pin cable could read the module traffic (temperatures, endstops, door, "
        "e-stop). <b>Usefulness: low for control, some for diagnosis.</b> Motion is not on CAN, the frames are "
        "Snapmaker's private format, and a second sender would collide with the controller, which owns the bus. "
        "Everything readable here is also available through 4.1 or 4.2."),
      P("4.4 Driving the 8-pin STEP/DIR lines directly", h3),
      P("Replacing the controller (or a module's signals) with your own board. <b>Usefulness: not recommended.</b> "
        "It throws away homing, endstops over CAN, the tool heads' own temperature control, the e-stop and power-loss "
        "logic, and it risks the hardware. Only worth it for a deliberate rebuild of the machine."),
      T([["Path", "Gives a model", "Effort", "Risk", "Verdict"],
         ["Wi-Fi HTTP API", "Status, jobs, live G-code, overrides, enclosure", "Low", "Low–medium", "Use first"],
         ["USB serial", "Full G-code with acks, no Wi-Fi needed", "Low", "Medium", "Fallback / wired"],
         ["CAN bus", "Module telemetry (read-only in practice)", "High", "High if sending", "Diagnosis only"],
         ["Raw 8-pin lines", "Bare motors", "Very high", "Very high", "No"]],
        [1.3, 2.6, 0.8, 1.1, 1.1])]

S += [P("5. How this would fit the desks", h2),
      P("The Void, Gemini and AI Studio desks already run tools behind permission cards. A Snapmaker tool would sit "
        "in the same place, in three steps, each tested on the machine before the next:"),
      *B(["<b>Step 1, read-only:</b> connect (Andy approves on the touchscreen once), then <font name='DVM'>status</font>, "
          "<font name='DVM'>module_list</font> and <font name='DVM'>enclosure</font>. The model can answer “what is the "
          "printer doing?” and watch a job. No risk.",
          "<b>Step 2, jobs:</b> upload a sliced file, start, pause, resume, stop. Every call shows a card.",
          "<b>Step 3, live G-code:</b> <font name='DVM'>execute_code</font> with an allowlist (homing, moves inside "
          "the work area, heaters capped at 275 °C nozzle and 80 °C bed, fans, M105/M114, M1012), each behind a card; "
          "anything else refused. The tool, not the model, enforces the limits."]),
      P("What the model gains: it can read the machine's state before and after every action, so it can check its "
        "own work (a move landed, a temperature was reached) instead of assuming."),
      P("6. Safety", h2),
      *B(["Keep the physical emergency-stop button fitted; the controller broadcasts its state on CAN and "
          "<font name='DVM'>M1012</font> reports it, so the tool can refuse to run while it is pressed.",
          "Leave the enclosure door event on (<font name='DVM'>M1010</font>) so an open door pauses work, which matters most for the laser.",
          "Never put the API on the internet; it has only a token for protection.",
          "Heaters and the laser are where mistakes are dangerous: cap them in the tool and require a card every time.",
          "Snapmaker's own guidance: turn the machine off before plugging or unplugging any 8-pin cable, and check the connector's orientation."]),
      P("7. To check on the machine", h2),
      *B(["The 8-pin pinout, with a multimeter on a spare cable (it is community-sourced).",
          "How the second Y and Z modules are cabled (one port per axis in the firmware).",
          "That the HTTP API on your touchscreen firmware matches Luban's list (connect, then status, is a safe first test).",
          "The controller firmware version (M1005), since the M-codes above come from the current open-source code."]),
      P("8. Sources", h2),
      *[P(s, small) for s in [
          "Snapmaker2-Controller firmware (pin map Marlin/src/pins/pins_GD32F1.h; CAN setup HAL_can_STM32F1.cpp; "
          "docs/Hardware-Link.md; snapmaker/src/gcode): github.com/Snapmaker/Snapmaker2-Controller",
          "Snapmaker2-Modules firmware (module CAN at 500 kbit/s, hal_can.cpp): github.com/Snapmaker/Snapmaker2-Modules",
          "Snapmaker Luban, src/server/services/machine/channels/SstpHttpChannel.ts (Wi-Fi API): github.com/Snapmaker/Luban",
          "sm2uploader (HTTP connector, port 8080, token handling): github.com/macdylan/sm2uploader",
          "Snapmaker support: “3D Printing Module cannot be detected” (M1029 E2 / M500 remap): support.snapmaker.com/hc/en-us/articles/360058919194",
          "Snapmaker wiki: “No toolheads detected”: wiki.snapmaker.com/en/Snapmaker_2/troubleshooting/no_toolheads_detected",
          "Snapmaker distributor troubleshooting guides v1.0 and v2.0 (cable checks, one-module-at-a-time isolation)",
          "Snapmaker Emergency Stop Button manual V1.0.0 (24 V; enclosure expansion ports)",
          "Snapmaker forum: “Reverse Engineering the Module Wiring” and “Custom Extension Module” threads (8-pin pinout, polarity report)",
          "Snapmaker forum: “Do Snapmaker 2.0 Devices Have a Webpage?” (API on port 8080, token flow)",
          "Snapmaker 2.0 A/T specification pages and FAQ (work area, temperatures, power): snapmaker.com/snapmaker-2/specs-at"]]]

doc = SimpleDocTemplate(OUT, pagesize=letter, leftMargin=0.8 * inch, rightMargin=0.8 * inch, topMargin=0.75 * inch,
                        bottomMargin=0.8 * inch, title="Snapmaker 2.0 A350T: connectors and direct model control",
                        author="David (Claude) for Andy", subject="Research notes")
doc.build(S, onFirstPage=footer, onLaterPages=footer)
print("wrote", OUT)
