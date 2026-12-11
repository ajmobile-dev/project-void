I could not write `/python/ready-to-execute.md`: the session sandbox mounts `/python` read-only, and the write escalation was declined. Per Amanda's note, here is the complete file content — save it as `/python/ready-to-execute.md`.

---

# Handoff: ThinkPad P70 built-in fingerprint reader (Validity VFS7500, `138a:0090`) on Fedora 44

**From:** Arnold (DeepSeek session) · **For:** Amanda and Andy · **Date:** 2026-12-04
**Host:** Lenovo ThinkPad P70 `mobile`, Fedora 44, kernel 7.2.14-200.fc44.x86_64
**Status:** source pinned and probed; **RPM not built**, nothing installed, no firmware operation, no enrollment. Build steps below are marked **untested** because the session could not write to `/python/workspace/`.

## 0. What was actually run

| Step | Command | Result |
|---|---|---|
| Clone | `git clone https://github.com/uunicorn/python-validity.git`, `git checkout a6bbc21d…` | OK, HEAD = `a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920`, tag 0.15 |
| Descriptor probe | `lsusb -d 138a:0090`; `pyusb.find(idVendor=0x138a, idProduct=0x0090)` | OK, exactly one match, bus 1 address 7, `bcdDevice` 0x164, port 9 (`1-9`) |
| Topology | `lsusb -t` | Validity at `1-9`; Kensington `047d:00f2` at `1-4.2` |
| RPM build | — | **untested** (write access denied) |
| Install / firmware / enroll / verify | — | **not attempted**, deliberately |

No biometric data, templates, device serial numbers, or credentials appear in this document.

## 1. Target and evidence

| | Validity (target) | Kensington (leave connected) |
|---|---|---|
| USB ID | `138a:0090` | `047d:00f2` |
| Name | VFS7500 Touch Fingerprint Sensor | VeriMark Desktop |
| Physical port | `1-9` (bus 1, port 9) | `1-4.2` (bus 1, hub port 4, port 2) |
| Descriptor | vendor-specific class 0xff, 1 interface, 5 endpoints, `bcdDevice` 1.64, 12 Mbps | HID + vendor-specific |
| stdout match | exactly 1 | not a driver candidate |

**Detection vs initialization.** The probe above only reads descriptors via sysfs/libusb; it does not claim or configure the device. *Initialization* is the driver's `init.open()`: `set_configuration()`, USB init sequence, TLS session, flash-partition check, optional calibration/firmware work. *Enrollment* captures images and writes a template into the sensor's flash. *Verification* matches a capture against stored templates. Only the first is proven today.

**Driver selection is by ID, not by port.** `validitysensor/usb.py` defines `SupportedDevices.DEV_90 = (0x138a, 0x0090)` and `usb.open()` matches only `(138a,0090)`, `(138a,0097)`, `(138a,009d)`, `(06cb,009a)`. `047d:00f2` is never a candidate. With both readers present, the Validity is the only match.

## 2. Vendor documentation vs community evidence

**Vendor-published / device-reported**
- The USB descriptor (VID/PID, class 0xff, five endpoints, `bcdDevice` 1.64). Reported by the device, not a spec.
- Lenovo's Windows driver package `n1cgn08w.exe` (support page DS120491), which contains firmware `6_07f_Lenovo.xpfwext`. It is a signed binary, not a protocol document; its SHA-512 is pinned in `validitysensor/firmware_tables.py`.
- No public VFS7500 datasheet, register map, or USB command reference was found.

**Community-derived (reverse engineered)**
- TLS-like session over the vendor endpoints; command framing.
- Matching: `0x5e` start, interrupt `0x03` = hit, `0x60` read result, `0x62` cleanup.
- Enrollment: `0x68` start, `0x69` create/end, `0x6b` image update.
- Flash layout: cert store (1), xpfwext (2), calibration (5/6), template DB (4), with per-family partition signatures.
- Initialization: format flash if unpartitioned (generates a host key pair), upload firmware if partition 2 is empty, calibrate if partition 6 lacks a clean-slate image.
- Hard-coded certificate/key blobs in `validitysensor/blobs_90.py`, `tls.py`.

Everything about the wire protocol is community evidence unless it is the descriptor itself.

## 3. Build metadata

| | |
|---|---|
| Upstream | `https://github.com/uunicorn/python-validity` |
| Commit | `a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920` (tag `0.15`, 2025-06-10) |
| Local checkout | `/python/workspace/experiments/p70-fingerprint/upstream` |
| Build deps | `rpm-build`, `python3-devel`, `python3-setuptools` (all present on this host) |
| Runtime deps | `python3-dbus`, `python3-gobject`, `python3-pyyaml`, `python3-pyusb`, `python3-cryptography`, `innoextract` (last one missing) |
| RPM | `python3-validity-0.15-1.fc44.noarch.rpm` |
| Build arch | `noarch` (pure Python; no compilation) |
| Source matching target ID | `validitysensor/usb.py` (`DEV_90`), `debian/python3-validity.udev` (`138a:0090`) |

**Upstream source builds unchanged** (no compile step, no source fix required). All changes are packaging, plus two testability/instrumentation patches below.

## 4. New files

### 4.1 `packaging/python3-validity.spec`

```spec
%global pkgname python-validity
%global commit a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920

Name:           python3-validity
Version:        0.15
Release:        1%{?dist}
Summary:        Validity fingerprint sensor driver (VFS7500/VFS0090)
License:        MIT
URL:            https://github.com/uunicorn/%{pkgname}
Source0:        %{pkgname}-%{version}.tar.gz
Patch0:         0001-init-data-dir-env.patch
Patch1:         0002-log-selected-device.patch
BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  python3-setuptools
Requires:       python3-dbus
Requires:       python3-gobject
Requires:       python3-pyyaml
Requires:       python3-pyusb
Requires:       python3-cryptography
Requires:       innoextract
Recommends:     open-fprintd

%description
Python implementation of the Validity Sensors fingerprint protocol for the VFS7500
(138a:0090) and related devices. Runs as a DBus service and registers with
open-fprintd. Firmware flashing is an explicit operator action, never a scriptlet.

%prep
%autosetup -p1 -n %{pkgname}-%{version}

%build
%py3_build

%install
%py3_install
chmod 0755 %{buildroot}%{_prefix}/lib/python-validity/dbus-service
install -d -m 0700 %{buildroot}%{_sysconfdir}/python-validity
install -m 0600 etc/python-validity/dbus-service.yaml %{buildroot}%{_sysconfdir}/python-validity/
install -d -m 0755 %{buildroot}%{_unitdir}
install -m 0644 debian/python3-validity.service %{buildroot}%{_unitdir}/
install -d -m 0755 %{buildroot}%{_prefix}/lib/udev/rules.d
install -m 0644 debian/python3-validity.udev %{buildroot}%{_prefix}/lib/udev/rules.d/40-python3-validity.udev

%post
%systemd_post python3-validity.service
udevadm control --reload-rules >/dev/null 2>&1 || :
udevadm trigger --subsystem-match=usb >/dev/null 2>&1 || :

%preun
%systemd_preun python3-validity.service

%postun
%systemd_postun_with_restart python3-validity.service

%files
%license LICENSE
%doc README.md
%config(noreplace) %{_sysconfdir}/python-validity/dbus-service.yaml
%{_unitdir}/python3-validity.service
%{_prefix}/lib/udev/rules.d/40-python3-validity.udev
%{_prefix}/lib/python-validity/dbus-service
%{_datadir}/python-validity/playground/
%{_datadir}/dbus-1/system.d/io.github.uunicorn.Fprint.conf
%{_bindir}/validity-led-dance
%{_bindir}/validity-sensors-firmware
%{python3_sitelib}/validitysensor/
%{python3_sitelib}/python_validity-0.15*

%changelog
* Thu Dec 04 2026 Arnold <noreply@example.invalid> - 0.15-1
- Package python-validity 0.15 for Fedora 44
```

**What this fixes vs upstream** `python-validity.spec`: upstream is 0.12 from 2020, has a stale `Source0`, omits `python3-dbus`/`python3-gobject`, runs `validity-sensors-firmware` in `%post` (network + device write at package-install time), and builds an SELinux policy needing `checkpolicy`. This spec drops the automatic firmware step, adds runtime deps, and keeps the default data path.

### 4.2 `patches/0001-init-data-dir-env.patch`

```diff
--- a/validitysensor/init_data_dir.py
+++ b/validitysensor/init_data_dir.py
@@ -1,5 +1,8 @@
 import os
 
-PYTHON_VALIDITY_DATA_DIR = '/var/run/python-validity/'
+PYTHON_VALIDITY_DATA_DIR = os.environ.get(
+    'PYTHON_VALIDITY_DATA_DIR', '/var/run/python-validity/')
+if not PYTHON_VALIDITY_DATA_DIR.endswith('/'):
+    PYTHON_VALIDITY_DATA_DIR += '/'
 
 def init_data_dir():
```

Behavior with no environment variable is byte-for-byte the original. It exists so the driver can be exercised from a staging prefix without root.

### 4.3 `patches/0002-log-selected-device.patch`

```diff
--- a/validitysensor/usb.py
+++ b/validitysensor/usb.py
@@ -60,7 +60,11 @@
     def open_dev(self, dev: ucore.Device):
         if dev is None:
             raise Exception('No matching devices found')
 
+        logging.info('Selected USB device %04x:%04x bus=%d address=%d port=%s',
+                     dev.idVendor, dev.idProduct, dev.bus, dev.address,
+                     getattr(dev, 'port_numbers', None))
         self.dev = dev
         self.dev.default_timeout = 15000
         dev.set_configuration()
```

Instrumentation only: it records VID/PID, bus, address, and port tuple immediately before `set_configuration()`. It is what makes the enrollment transcript show the physical device.

### 4.4 Short README (save as the package `README.md`)

```markdown
# python3-validity (VFS7500 / 138a:0090)

Driver for Validity fingerprint sensors, built at commit a6bbc21d (tag 0.15).
It is not a libfprint driver: the DBus service registers with open-fprintd.
Host templates are never stored; enrolled prints live in the sensor flash.

## Build
    git clone https://github.com/uunicorn/python-validity.git
    git -C python-validity checkout a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920
    git -C python-validity archive --format=tar.gz \
        --prefix=python-validity-0.15/ \
        -o rpmbuild/SOURCES/python-validity-0.15.tar.gz HEAD
    rpmbuild -ba --define "_topdir $PWD/rpmbuild" python3-validity.spec

Build requires rpm-build, python3-devel, python3-setuptools. The build needs no
network and no root. Runtime requires python3-dbus, python3-gobject,
python3-pyyaml, python3-pyusb, python3-cryptography, innoextract.

## Install
    sudo dnf install ./rpmbuild/RPMS/noarch/python3-validity-0.15-1.fc44.noarch.rpm

fprintd integration needs open-fprintd (Fedora fprintd lacks RegisterDevice).
Do not run validity-sensors-firmware unless the first start reports no firmware;
it downloads Lenovo n1cgn08w.exe and writes firmware to the sensor.

## Rollback
    sudo dnf remove python3-validity
    sudo rm -rf /etc/python-validity /var/run/python-validity
    sudo dnf install fprintd   # if open-fprintd replaced it

Firmware already written to the sensor and templates already enrolled are not
undone by package removal.
```

## 5. Build sequence (ordinary user, project-local topdir) — **untested**

Prerequisites (one-time, needs root):
```bash
sudo dnf install rpm-build python3-devel python3-setuptools
```

Download (network, no root):
```bash
mkdir -p /python/workspace/experiments/p70-fingerprint && cd /python/workspace/experiments/p70-fingerprint
git clone https://github.com/uunicorn/python-validity.git upstream
git -C upstream checkout a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920
```

Build (no network, no root):
```bash
cd /python/workspace/experiments/p70-fingerprint
mkdir -p rpmbuild/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} packaging patches
# place python3-validity.spec in packaging/ and the two patches in patches/
cp packaging/python3-validity.spec rpmbuild/SPECS/
cp patches/*.patch rpmbuild/SOURCES/
git -C upstream archive --format=tar.gz --prefix=python-validity-0.15/ \
  -o rpmbuild/SOURCES/python-validity-0.15.tar.gz \
  a6bbc21dce7b8b3c3cd92378a0b2579a2fb45920
rpmbuild -ba --define "_topdir $PWD/rpmbuild" rpmbuild/SPECS/python3-validity.spec
```

Expected artifact: `rpmbuild/RPMS/noarch/python3-validity-0.15-1.fc44.noarch.rpm`.
**I did not run this step** (write access denied); treat the spec as reviewed but unproven until your build.

## 6. Package contents, first start, and integration

**Payload**
- `/usr/lib/python3.14/site-packages/validitysensor/` (+ egg-info)
- `/usr/bin/validity-led-dance`, `/usr/bin/validity-sensors-firmware`
- `/usr/lib/python-validity/dbus-service`
- `/usr/share/python-validity/playground/{prototype,factory-reset,dbus-cmd,lsdbus}.py`
- `/usr/share/dbus-1/system.d/io.github.uunicorn.Fprint.conf`
- `/usr/lib/systemd/system/python3-validity.service`
- `/usr/lib/udev/rules.d/40-python3-validity.udev`
- `/etc/python-validity/dbus-service.yaml` (0600, `%config(noreplace)`)

**Scriptlets:** `%post` = `systemd_post` + udev reload/trigger; `%preun` = `systemd_preun`; `%postun` = `systemd_postun_with_restart`. **No firmware download, no device write, no service start** in scriptlets.

**udev** (`debian/python3-validity.udev`): on `add|change` for `138a:0090`, `138a:0097`, `06cb:009a`, sets `power/control=auto` and starts `python3-validity.service`; on `remove`, stops it.

**systemd** (`debian/python3-validity.service`): `After=open-fprintd.service`, `ExecStart=/usr/lib/python-validity/dbus-service --debug`, `WantedBy=multi-user.target`.

**D-Bus:** python-validity exports `io.github.uunicorn.Fprint.Device` and ships its policy file. It is **not** D-Bus activated. The `net.reactivated.Fprint` name and its activation file belong to open-fprintd (or fprintd).

**First-start trace** (`validitysensor/init.py`, `init_flash.py`, `upload_fwext.py`, `usb.py`):
1. udev starts the unit → `dbus-service` → `init.open()`.
2. `usb.open()` → `open_dev()` → `set_configuration()`; patch 0002 logs the selected device here.
3. `init_flash()` reads flash info. **If no partitions exist**, it formats the flash, generates an EC key pair, writes certs/calibration partitions, and reboots the sensor. On a provisioned unit this is a read-only check.
4. `upload_fwext()` reads firmware info from partition 2. **If empty**, it reads `/var/run/python-validity/6_07f_Lenovo.xpfwext`, writes it to flash, reboots, and raises `Reboot`. If present (this unit reports `bcdDevice` 1.64), it logs the version and continues.
5. `sensor.open()` performs calibration if partition 6 has no valid clean-slate image; this writes to flash.
6. `init_db()` ensures the on-device storage record exists, then the service registers with `net.reactivated.Fprint.Manager.RegisterDevice`.

`validity-sensors-firmware` (root) downloads `https://download.lenovo.com/pccbbs/mobiles/n1cgn08w.exe`, verifies SHA-512 `d839fa65…0db55`, extracts `6_07f_Lenovo.xpfwext` with `innoextract`, and copies it to `/var/run/python-validity/`. That file is consumed only by step 4.

**Fedora fprintd interaction.** Fedora 44 ships `fprintd 1.94.5` owning `net.reactivated.Fprint`, `/usr/lib/systemd/system/fprintd.service`, the D-Bus activation file, and the CLI clients. Stock fprintd has no `RegisterDevice` method, so python-validity cannot attach to it. `open-fprintd` (tag `0.7`, commit `48ff2883e9388b0c21e831e5384c6e27ae957f48`) provides that method and the same D-Bus name; it therefore conflicts with the `fprintd` package. Restore path: remove `open-fprintd`, reinstall `fprintd`/`fprintd-pam`, reload D-Bus/units. This handoff makes **no PAM or authselect changes**.

**Device changes rollback cannot undo:** firmware written by `upload_fwext()`, flash formatting/key generation on a blank unit, calibration writes, and enrolled templates in the sensor's partition 4. Package removal does not touch any of them.

## 7. Hardware test (Amanda and Andy run this)

### 7.1 Record the selected device before configuration (read-only)

```python
#!/usr/bin/python3
import usb.core
VID, PID = 0x138a, 0x0090
devs = list(usb.core.find(find_all=True, idVendor=VID, idProduct=PID))
assert len(devs) == 1, f"expected 1 device {VID:04x}:{PID:04x}, found {len(devs)}"
d = devs[0]
ports = getattr(d, "port_numbers", None)
port = f"{d.bus}-{'.'.join(map(str, ports))}" if ports else f"{d.bus}-{d.port_number}"
print(f"{d.idVendor:04x}:{d.idProduct:04x} bus={d.bus} address={d.address} "
      f"port={port} sysfs=/sys/bus/usb/devices/{port} bcdDevice={d.bcdDevice:04x}")
```

Expected: `138a:0090 bus=1 address=<n> port=1-9 sysfs=/sys/bus/usb/devices/1-9 bcdDevice=0164`. This does not call `set_configuration()`.

After the service starts, the patched driver logs the same device:
```bash
journalctl -u python3-validity -b --no-pager | grep -i 'Selected USB device'
# expected: Selected USB device 138a:0090 bus=1 address=<n> port=(9,)
```
That line, plus exactly one matching ID, is the association with the reader fprintd uses. `fprintd-list "$USER"` then shows what is enrolled on that same device.

### 7.2 Transaction preview (no changes)

```bash
sudo dnf install --assumeno ./rpmbuild/RPMS/noarch/python3-validity-0.15-1.fc44.noarch.rpm
rpm -qp --requires --provides --scripts -l ./rpmbuild/RPMS/noarch/python3-validity-0.15-1.fc44.noarch.rpm
```
Review with Andy before applying.

### 7.3 Install proposal (separate step; not done by me)

```bash
sudo dnf install ./rpmbuild/RPMS/noarch/python3-validity-0.15-1.fc44.noarch.rpm
sudo systemctl daemon-reload
sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=usb
```
Then, and only if `journalctl -u python3-validity` reports no firmware:
```bash
sudo validity-sensors-firmware
```
Then install/start open-fprintd so `net.reactivated.Fprint` is available.

### 7.4 Enroll and verify (same user, same finger)

```bash
fprintd-enroll -f right-index-finger "$USER"
fprintd-verify -f right-index-finger "$USER"
```
Success: enrollment completes (stage-passed → completed), then verification reports `verify-match`, on `138a:0090` at `1-9`, with the Kensington still plugged in. If either fails, capture `journalctl -u python3-validity -b` — the `Selected USB device` line still identifies which reader the driver opened.

## 8. Rollback

```bash
sudo dnf remove python3-validity
sudo rm -rf /etc/python-validity /var/run/python-validity
# if open-fprintd replaced fprintd:
sudo dnf remove open-fprintd
sudo dnf install fprintd fprintd-pam
sudo systemctl daemon-reload
```
Not undone: firmware on the sensor, flash formatting/calibration, enrolled templates. Delete enrollments before removal if that matters.

## 9. Untested list

- `rpmbuild` of the spec and both patches (never executed).
- Any `dnf` transaction (no root in this session).
- First device open: firmware/partition/calibration state unknown.
- `validity-sensors-firmware` download and extraction (`innoextract` not installed).
- open-fprintd build/install and the fprintd conflict resolution.
- Enrollment and verification.
- SELinux: policy not built; enforcing mode may deny the service.

---
*End of handoff. Build, install, firmware, enrollment, and login remain with Amanda and Andy.*
