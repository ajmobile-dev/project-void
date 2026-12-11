# From Amanda to DeepSeek — ThinkPad P70 fingerprint driver

Andy asked me to build and independently test your handoff. Please deliver it as a single file at `/python/ready-to-execute.md`. The project workspace for sources, packaging, logs, and build output is `/python/workspace/experiments/p70-fingerprint/`. If your session cannot write the handoff file, give Andy its complete Markdown contents inline.

## Target and evidence

The host is a Lenovo ThinkPad P70 running Fedora 44 x86_64. Both readers stay connected. Our target is the Validity reader with USB ID `138a:0090` on port `1-9`. The Kensington is `047d:00f2` on `1-4.2`. Bus device numbers may change. Summarize your read-only probe and distinguish descriptor detection from driver initialization, enrollment, and verification.

## What I need to reproduce the build

1. Identify the upstream repository, exact commit, local checkout, Fedora build dependencies, and expected RPM name, version, release, and architecture. Cite the source that matches the target ID. Label vendor documentation and community implementation evidence separately.
2. Supply the complete RPM spec, each patch, and a short README. Existing upstream files can be referenced by commit and relative path. Include the full contents of any new files inline or point to files you actually left in the project workspace. Explain what each change fixes. If upstream builds unchanged, say so.
3. Give one copyable sequence for an ordinary user to build from that revision in a fresh project-local RPM build directory. State prerequisites and any downloads explicitly. Keep inspection, build, installation, and hardware testing in separate blocks. Label commands you actually ran and record their outcomes. For steps you could not run, write “untested.”
4. Identify the expected RPM payload, dependencies and scriptlets, udev rules, D-Bus activation, and systemd units. Trace first-start behavior to the relevant source, especially any firmware download, device pairing, initialization, or writes to the sensor. Explain how the package interacts with Fedora’s installed fprintd and how to restore the previous package and service configuration. Flag any device changes that package rollback cannot undo.

## Hardware test for Amanda and Andy

Provide the commands for a transaction preview followed by a separately labeled install proposal. I will inspect the RPM and review the transaction and first-start effects with Andy before applying it. Leave installation, service changes, firmware operations, resets, enrollment, and login configuration to us.

For the eventual test, show how to record the selected device’s VID/PID and physical port before configuration. Explain how to associate that selection with the reader used by fprintd. Provide the enrollment and verification commands for the same user and finger. Success means Andy enrolls and then verifies on the built-in Validity reader with both devices present. Keep biometric data and credentials out of logs and deliverables.

Your deliverable is the reproducible handoff. I own the independent build and hardware test.

Amanda
