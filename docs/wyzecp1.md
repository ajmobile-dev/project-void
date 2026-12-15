Andy, the **WYZECP1 is the original Wyze Cam Pan V1**, released in 2018. Internally, it's a Linux-capable embedded computer with motorized pan and tilt, hardware video encoding, Wi-Fi, audio, and removable storage.

Interestingly, there are **two documented hardware variants**.

# WYZECP1 — Hardware specifications

## 1. Processor and memory

| Component | Specification |
|---|---|
| Manufacturer | Wyze Labs |
| Model | WYZECP1 |
| Internal model identifier | `WYZECP1_JEF` |
| SoC | Ingenic T20X |
| Architecture | XBurst 1, MIPS32 |
| CPU | Single-core |
| CPU frequency | Approximately 1 GHz* |
| RAM | 128 MB |
| Flash storage | 16 MB SPI NOR |
| Operating system | Embedded Linux |
| Bootloader | U-Boot |
| Image signal processor | Integrated ISP |
| Hardware video encoding | H.264 |
| Dedicated AI accelerator | None documented |

*The CPU frequency is a platform estimate. I haven't independently verified the factory clock configuration.*

## 2. Hardware revisions

The Thingino firmware project documents two distinct configurations for this camera.

| Component | Variant A | Variant B |
|---|---|---|
| Processor | Ingenic T20X | Ingenic T20X |
| RAM | 128 MB | 128 MB |
| Flash | 16 MB | 16 MB |
| CMOS sensor | SOI JXF22 | SOI JXF23 |
| Wi-Fi chipset | Realtek RTL8189ETV | Realtek RTL8189FTV |
| Wi-Fi driver | RTL8189ES | RTL8189FS |

This distinction matters if you're considering replacing the factory firmware.

## 3. Camera and optics

| Feature | Specification |
|---|---|
| Sensor resolution | 2 megapixels |
| Maximum resolution | 1920 × 1080 |
| Aspect ratio | 16:9 |
| Daytime frame rate | 15 FPS originally documented |
| Alternative firmware configuration | 20 FPS |
| Field of view | 120° |
| Digital zoom | 8× |
| Optical zoom | None |
| Focus | Fixed |
| Video compression | H.264 |
| Night vision | Infrared monochrome |
| Infrared LEDs | 6 |
| Night vision distance | Approximately 30 ft / 9 m |
| IR-cut filter | Mechanically switched |
| Ambient light sensor | Yes |
| Image rotation | 180° |

## 4. Mechanical movement

| Feature | Specification |
|---|---|
| Horizontal pan | 360° |
| Vertical tilt | 93° |
| Motorized axes | 2 |
| Horizontal motor control | Four GPIO lines |
| Vertical motor control | Four GPIO lines |
| Horizontal travel | 2,590 configured steps |
| Vertical travel | 710 configured steps |
| Automatic homing | Supported |
| Motion tracking | Supported |
| Programmable waypoints | Supported |
| Tripod mount | Standard ¼″-20 |

The Thingino configuration gives us enough information to independently control both motors.

The nominal movement resolution works out to approximately **0.139° per horizontal step and 0.131° per vertical step**, before accounting for mechanical backlash.

## 5. Networking and connectivity

| Feature | Specification |
|---|---|
| Wi-Fi | IEEE 802.11 b/g/n |
| Frequency | 2.4 GHz |
| 5 GHz | No |
| Wi-Fi interface | SDIO |
| Ethernet | No native Ethernet |
| Bluetooth | None documented |
| USB-A | Rear accessory port |
| Micro-USB | Power input |
| USB OTG controller | Supported by community firmware |
| microSD | Yes |
| RTSP | Available through compatible alternative firmware |
| ONVIF | Available through compatible alternative firmware |

## 6. Audio

| Feature | Specification |
|---|---|
| Built-in microphone | Yes |
| Built-in speaker | Yes |
| Two-way audio | Yes |
| Sound detection | Yes |
| Smoke alarm recognition | Supported through software |
| CO alarm recognition | Supported through software |
| Microphone array | None documented |

## 7. Storage

Wyze's current support documentation lists the following capacities.

| Filesystem | Supported capacities |
|---|---|
| FAT32 | 8, 16, 32 GB |
| exFAT | 64, 128, 256 GB |
| Recommended speed | Class 10 or better |
| Continuous recording | Yes |
| Event recording | Yes |
| Circular recording | Yes |
| Internal firmware storage | 16 MB |

Compatibility with larger cards can depend on installed firmware.

## 8. Electrical and physical specifications

| Feature | Specification |
|---|---|
| Input voltage | 5 V DC |
| Recommended power supply | 2 A |
| Maximum adapter capacity | 10 W |
| Typical published consumption | 2–4 W |
| AC adapter input | 100–240 V |
| Power connector | Micro-USB |
| Included cable | 6 ft |
| Battery | None |
| Dimensions | Approximately 127 × 56 × 56 mm |
| Operating temperature | 0–40°C / 32–104°F |
| Weatherproofing | Indoor use |
| Status indicators | Blue and yellow LEDs |
| Physical controls | Setup/reset button |

# 9. GPIO assignments

**This is probably the most interesting part from an engineering perspective.** I located the actual community firmware board configuration for the JXF22 variant.

| Hardware function | GPIO |
|---|---|
| IR-cut filter | 26, 25 |
| Yellow status LED | 38 |
| Blue status LED | 39 |
| Reset/setup button | 46 |
| USB enable | 47 |
| SD card power | 48 |
| Infrared illumination | 49 |
| Pan motor | 54, 53, 52, 51 |
| SD card detection | 59 |
| Wireless enable | 62 |
| Speaker enable | 63 |
| Tilt motor | 80, 79, 76, 75 |

These are Linux GPIO identifiers from the firmware configuration. They aren't physical connector pin numbers.

# 10. Alternative firmware

There are already open-source projects supporting this hardware.

| Project | Purpose |
|---|---|
| [Thingino](https://thingino.com/cameras/63) | Complete replacement Linux camera firmware |
| [Dafang Hacks](https://github.com/EliasKotlyar/Xiaomi-Dafang-Hacks) | Alternative firmware and local camera functionality |
| [Docker Wyze Bridge](https://github.com/mrlt8/docker-wyze-bridge) | Local video integration while retaining compatible Wyze firmware |

**Thingino would be my first choice to investigate for custom development.** It already has board-specific configurations for both WYZECP1 variants.

Potential capabilities include:

- Local RTSP streaming
- ONVIF integration
- MQTT messaging
- Independent pan and tilt control
- Local audio capture
- Speaker control
- Infrared illumination control
- Local recording
- Custom embedded Linux applications
- Operation independently of Wyze's cloud

# 11. Potential integration with Project Void

If you're thinking what I suspect you're thinking, this could become a relatively inexpensive, distributed sensory endpoint for Delores.

```text
                 Project Void
                 AI Services
                      │
              MCP Camera Service
                      │
           ┌──────────┼──────────┐
           │          │          │
         Office   Living Room   Garage
         WYZECP1   WYZECP1     WYZECP1
           │          │          │
         Vision     Vision     Vision
         Audio      Audio      Audio
         PTZ        PTZ        PTZ
```

Each camera could provide:

- Eyes through RTSP.
- Ears through its microphone.
- A voice through its speaker.
- Head movement through its motors.
- Night vision through its IR hardware.
- Local event buffering through microSD.

I'd keep image recognition, voice identification, speech recognition, and inference on your backend. The T20X has sufficient resources for embedded camera duties, but its 128 MB of RAM severely limits modern on-device AI workloads.

## Research sources

- [Thingino — Wyze Cam Pan V1 hardware database](https://thingino.com/cameras/63)
- [Thingino — JXF22 board configuration and GPIO assignments](https://github.com/themactep/thingino-firmware/tree/master/configs/cameras/wyze_campan1_t20x_jxf22_rtl8189etv)
- [Thingino — JXF23 board configuration](https://github.com/themactep/thingino-firmware/tree/master/configs/cameras/wyze_campan1_t20x_jxf23_rtl8189ftv)
- [Ingenic T20 processor and RAM definitions](https://github.com/themactep/thingino-firmware/blob/master/soc/ingenic/t20.mk)
- [Wyze — Original camera FAQ and electrical specifications](https://support.wyze.com/hc/en-us/articles/7990631096091)
- [Wyze — Pan, tilt and zoom specifications](https://support.wyze.com/hc/en-us/articles/360029833132)
- [Wyze — microSD compatibility](https://support.wyze.com/hc/en-us/articles/360029728632)
- [PCMag — Original Wyze Cam Pan hardware review](https://www.pcmag.com/reviews/wyze-cam-pan)

I couldn't independently verify the FCC internal photographs, exact lens focal length, microphone and speaker part numbers, factory CPU clock, or motor manufacturer.

**How many of these do you have lying around?**
