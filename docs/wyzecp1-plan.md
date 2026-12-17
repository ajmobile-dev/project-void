# Wyze Cam Pan v1 (WYZECP1) as USB "eyes" for the dashboard

Brief for whoever picks this up (DeepSeek or another assistant). Written 2026-12-16 by David.

## Goal
Custom firmware for the WYZECP1 so it acts purely as a peripheral for the v8 dashboard:
- video to the host, as fast as possible
- mic audio to the host
- audio from the host to the camera speaker
- fast, responsive pan/tilt
- nothing else: headless, no cloud, no Wyze app

## Confirmed facts (with sources)
- SoC: Ingenic T20X (MIPS32). Wi-Fi: RTL8189ES (SDIO). Source: thingino Hualai camera table.
- thingino (open-source Ingenic camera firmware, Buildroot-based) supports the Pan V1.
  https://github.com/themactep/thingino-firmware , wiki page "Camera: Wyze Cam Pan V1"
- thingino flashes over USB boot mode with thingino-dfu or the Web Flasher (Ingenic Cloner is no longer supported).
  https://github.com/themactep/thingino-firmware/wiki/USB-Boot-Mode
- The rear USB-A port is a host/accessory port. Wyze's official webcam firmware makes the v2 and Pan work as a USB webcam, so the SoC's USB device mode is wired to a port.
  https://forums.wyze.com/t/turn-a-wyze-cam-into-a-webcam-wiki/95432

## Not yet confirmed (verify against code or the board, do not guess)
- Which physical port carries USB device-mode data on the Pan V1 (expected: micro-USB power port).
- Exact thingino camera config name for this board (look in the thingino repo's camera configs; hardware rev DF3-IFPM01 V1.4).
- Whether Ingenic's 3.10 kernel in thingino has the USB gadget pieces needed: UVC (f_uvc or g_webcam), UAC (f_uac1 or f_uac2), ACM (f_acm), and configfs.
- The motor driver interface (thingino's motor module and its ioctl/sysfs API).

## Design
- Kernel: Ingenic 3.10 from thingino. The camera hardware (ISP, encoder, sensor) needs Ingenic's closed modules and libimp, so mainline is not an option.
- USB gadget, composite:
  1. UVC webcam: MJPEG from the T20 hardware JPEG encoder. Expose UVC Camera Terminal pan/tilt (CT_PANTILT_ABSOLUTE/RELATIVE) and map those to the motors.
  2. UAC: mic capture to the host, playback from the host to the speaker.
  3. ACM serial console for debugging (optional).
- Userspace: one daemon that does libimp, then the JPEG encoder, then the UVC gadget, handles UVC control requests for pan/tilt and drives the motors, and bridges ALSA to UAC. No Wi-Fi, web UI or RTSP in the final image (keep them in a debug build only).
- Host side: Chromium sees a normal pan/tilt webcam with mic and speaker. The dashboard uses getUserMedia, plus Chrome's camera PTZ constraints (pan/tilt) to move it. No streaming server is needed.
- Why not RTSP: the latency comes from encoder buffering, network jitter and the client buffer. UVC MJPEG over USB should be about 1-3 frames (50-100 ms). WebRTC over Wi-Fi (150-300 ms) is the fallback if the camera can't be cabled.

## Steps
1. Baseline: flash Wyze's official webcam firmware (SD card method), plug into the host, and measure latency (v4l2 plus a stopwatch on screen). This proves the port and cable.
2. Clone thingino and build the stock WYZECP1 image. Don't flash yet.
3. Back up the camera's original flash (thingino or USB-boot tooling) before writing anything.
4. Flash stock thingino, confirm video, audio and motors work.
5. Kernel config: enable the USB gadget pieces (UVC, UAC, ACM, configfs). Rebuild.
6. Write the gadget daemon (C): MJPEG to UVC first, then UAC, then the pan/tilt controls.
7. Strip the image to the minimal services. Measure latency against step 1.
8. Dashboard: add the camera tab using getUserMedia and the PTZ constraints.

## Prerequisites to download ahead of time

### Host packages (Fedora; run with sudo)
```
dnf install git make gcc gcc-c++ bc bison flex ncurses-devel perl python3 which patch gawk diffutils findutils file cpio rsync unzip wget curl xz lzop u-boot-tools openssl-devel elfutils-libelf-devel dialog ccache
dnf install v4l-utils ffmpeg-free mpv alsa-utils usbutils picocom guvcview
```
The first line is the Buildroot/thingino build. The second is testing the camera from the host (V4L2, playback, audio, serial). thingino's repo has its own dependency check script; run it after cloning and install anything it reports.

### Source and toolchain
- thingino repo: `git clone --recurse-submodules https://github.com/themactep/thingino-firmware /python/thingino`
- Buildroot package sources: after choosing the camera config, run Buildroot's `make source` (or thingino's equivalent target) to fetch every package tarball, so later builds work offline. Expect a few GB.
- thingino's prebuilt MIPS toolchain: it downloads on first build. Run one build while online.
- thingino-dfu (USB flasher): https://github.com/themactep/thingino-firmware/wiki/USB-Boot-Mode

### Firmware files
- Wyze official webcam firmware for Cam Pan v1 (support.wyze.com, "Wyze Cam as webcam"), for step 1.
- Latest Wyze stock firmware for Cam Pan v1, to restore if needed.

### Hardware
- micro-USB data cable (not charge-only), tested with `lsusb` on a known device.
- microSD card, 32 GB or smaller, FAT32 (Wyze firmware flashing).
- USB-to-TTL 3.3 V serial adapter plus jumper wires (serial console if USB gadget bring-up fails).
- Small Phillips screwdriver (to open the case for serial pads and USB-boot pads).
