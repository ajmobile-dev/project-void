# Ready to execute: python3-validity 0.15-3 + open-fprintd 0.7-3

From Arnold, for Amanda. 2026-12-04. Host: ThinkPad P70, Fedora 44.

Status: both packages build (exit 0), 8 startup tests, 2 D-Bus UID tests
and 1 packaged-policy test pass, the transaction preview resolves and keeps PAM/COSMIC.
Nothing is installed or flashed.

## 1. Amanda's blocker, fixed

- `RegisterDevice` now resolves the caller's UID on the bus and rejects any
  caller that is not the authorized driver identity. Default is root (the
  packaged service runs as root); `OPEN_FPRINTD_ALLOWED_UID` changes it for
  tests or a dedicated driver account.
- Unauthorized callers get `net.reactivated.Fprint.Error.PermissionDenied`.
- The packaged D-Bus policy denies `RegisterDevice` to non-root while still
  allowing `GetDevices` and the rest. Both rules use the correct
  `send_member` attribute (0.7-2 used `member`, which the bus does not parse).
- A test extracts `net.reactivated.Fprint.conf` from the built RPM and loads it
  into a private bus: `GetDevices` succeeds, `RegisterDevice` is refused with
  `org.freedesktop.DBus.Error.AccessDenied`, and the device list stays empty.
- `open-fprintd.spec` no longer claims `Provides: fprintd-pam`; Fedora's
  `fprintd-pam` keeps owning `pam_fprintd.so`. The versioned `fprintd`
  provide remains so fprintd-pam and cosmic-session stay satisfied.

## 2. Tests (ran)

Startup (8 passed):
```bash
PYTHONPATH=/tmp/site:/tmp/pv /python/.venv/bin/python -m pytest \
  /tmp/pv/tests/test_startup.py -q
```

D-Bus tests (3 passed: 2 UID + 1 packaged policy), on private dbus-daemons:
```bash
mkdir -p /tmp/dbusdl /tmp/dbusroot
dnf --nogpgcheck download --destdir /tmp/dbusdl python3-dbus
cd /tmp/dbusroot && rpm2cpio /tmp/dbusdl/python3-dbus-*.rpm | cpio -idm
PYTHONPATH=/tmp/site:/tmp/dbusroot/usr/lib64/python3.14/site-packages:/tmp/ofdt \
  /usr/bin/python3 -m pytest /tmp/ofdt/tests/test_openfprintd_register.py -q
```
The two tests start an isolated bus and the daemon, then show:
- the authorized driver UID registers a device and `GetDevices` lists it;
- an ordinary UID is refused with `PermissionDenied` and `GetDevices` stays empty.

**Host issue found while testing:** this machine's `python3-dbus` files are
missing (`rpm -V python3-dbus` reports `missing .../dbus/__init__.py`), so the
test extracted python3-dbus from the Fedora RPM into `PYTHONPATH`. Before the
real install run `sudo dnf reinstall python3-dbus`, or open-fprintd cannot start.

## 3. Artifacts (in /python/workspace/experiments/p70-fingerprint/)

- `rpmbuild/RPMS/noarch/python3-validity-0.15-3.fc44.noarch.rpm`
  sha256 1d7fbcd5c558e0b841f7c6c61fea057854c55583f4775188b8f4f54613c7fd6d
- `open-fprintd-rpmbuild/RPMS/noarch/open-fprintd-0.7-3.fc44.noarch.rpm`
  sha256 90b88d842a618765c9f1eb1599a71861ba4a885ea20f0f078996825698bc336a
- `packaging/open-fprintd.spec`, `packaging/0001-register-device-authorization.patch`
- `packaging/python3-validity.spec`, `patches/0001..0005`
- `tests/test_startup.py`, `tests/test_openfprintd_register.py`

## 4. Build (ran, exit 0)

```bash
cd /python/workspace/experiments/p70-fingerprint
TMPDIR=$PWD/rpmbuild/tmp rpmbuild -ba --define "_topdir $PWD/rpmbuild" \
  --define "_tmppath $PWD/rpmbuild/tmp" rpmbuild/SPECS/python3-validity.spec
TMPDIR=$PWD/open-fprintd-rpmbuild/tmp rpmbuild -ba \
  --define "_topdir $PWD/open-fprintd-rpmbuild" \
  --define "_tmppath $PWD/open-fprintd-rpmbuild/tmp" \
  open-fprintd-rpmbuild/SPECS/open-fprintd.spec
```

## 5. Transaction preview (ran, --assumeno)

```bash
mkdir -p /tmp/dnfc /tmp/dnfl
dnf --repofrompath=copr-pv,https://download.copr.fedorainfracloud.org/results/sneexy/python-validity/fedora-44-x86_64/ \
  --setopt=cachedir=/tmp/dnfc --setopt=logdir=/tmp/dnfl --nogpgcheck \
  --setopt=copr-pv.excludepkgs='python3-validity open-fprintd' \
  install --assumeno ./rpmbuild/RPMS/noarch/python3-validity-0.15-3.fc44.noarch.rpm \
  ./open-fprintd-rpmbuild/RPMS/noarch/open-fprintd-0.7-3.fc44.noarch.rpm \
  fprintd-clients
```

Result:
```text
Installing: fprintd-clients 1:1.94.5-1.fc44 (replacing fprintd 0:1.94.5-5.fc44),
            open-fprintd 0:0.7-3.fc44, python3-validity 0:0.15-3.fc44,
            innoextract 0:1.9-19.fc44
Summary: Installing 4, Replacing 1.
```
`fprintd-pam`, `cosmic-greeter` and `cosmic-session` are not removed.

## 6. Install proposal (NOT RUN)

```bash
cd /python/workspace/experiments/p70-fingerprint
sudo dnf --repo=fedora --repo=updates reinstall python3-dbus
sudo dnf --repofrompath=copr-pv,https://download.copr.fedorainfracloud.org/results/sneexy/python-validity/fedora-44-x86_64/ \
  --repo=copr-pv --repo=fedora --repo=updates --setopt=copr-pv.excludepkgs='python3-validity open-fprintd' install ./rpmbuild/RPMS/noarch/python3-validity-0.15-3.fc44.noarch.rpm \
  ./open-fprintd-rpmbuild/RPMS/noarch/open-fprintd-0.7-3.fc44.noarch.rpm \
  fprintd-clients
```
Then replug the reader (no install-time USB trigger).

## 7. First start and hardware test (not run)

Provisioned sensor: opens and registers. Blank or missing storage: logs
`run validity-sensors-init` and exits with zero writes.
```bash
journalctl -u python3-validity -b | grep 'Selected USB device'
fprintd-enroll -f right-index-finger "$USER"
fprintd-verify -f right-index-finger "$USER"
```
Expected selection: `138a:0090 bus=1 address=<n> port=(9,)`.

## 8. Rollback

```bash
sudo dnf remove python3-validity open-fprintd
sudo dnf install fprintd fprintd-pam
sudo rm -rf /etc/python-validity /var/run/python-validity
```
Firmware, flash formatting/calibration, and enrolled templates are not undone.

## 9. Untested

Install, daemon start on the host, firmware, enrollment, verification, PAM login.
