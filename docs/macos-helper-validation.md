# Can Wakivo limit power changes to its own app?

**The current launcher cannot serve as the trusted client.** An ordinary
macOS user can run different Python code with the same signed launcher.
A dedicated native executable can enforce a narrower boundary without an
Apple developer identity. Our test checked peer identity in a login session.
The separate system-helper tests below use disposable GitHub runners.

## What passed on macOS 27.2.1

The [probe](../scripts/macos-trust/check.py) builds small native programs,
signs them locally with ad-hoc signatures and hardened runtime enabled, and
registers temporary user jobs with random names. The [listener](../scripts/macos-trust/ping.c)
only answers a ping. Each end checks its peer using
[XPC code requirements](https://developer.apple.com/documentation/xpc/xpc_connection_set_peer_code_signing_requirement%28_%3A_%3A%29).

| Check | Observed result |
| --- | --- |
| Match only the app identifier | Two distinct executables with the same identifier both received replies. |
| Require the approved CodeDirectory hash (CDHash) | The approved build received a reply. The connection from the other build was interrupted. |
| Copy the approved executable byte for byte | The copy received a reply. The hash identifies a build, regardless of location or who started it. |
| Client expects the wrong listener hash | XPC reported a peer code signing requirement error. |
| Change the allowed hash to the second build | Only the second build received a reply. |
| Run from a temporary Wakivo wheel using an isolated uv environment | All nine exchanges gave the same results. All three test jobs unloaded. |
| Change the temporary Python launcher's startup module twice | Both modules executed with the original executable hash. |

The wheel test placed C source in a temporary copy of the package and compiled
it locally with Apple's Command Line Tools. The published package and production
build configuration are unchanged. This checks local wheel installation only.
A release shipping precompiled binaries would need [platform-specific wheel tags](https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/).

## System helper

The [GitHub-hosted matrix](../.github/workflows/macos-helper-validation.yml)
exercises a root LaunchDaemon on Apple Silicon (macOS 15 and 26) and Intel
(macOS 26). It uses no signing account or repository secrets. The system
test runs an ad-hoc signed native client under the unprivileged `_www`
account. The service checks the user, executable hash and installed path
on incoming requests. Another account, a copy at a different path and a
different build must all fail. The client also checks the daemon's hash.
On some macOS versions XPC drops the message silently. The test verifies
that the connection reached the listener, the request never reached its
handler, the state remained unchanged and the approved client still works.

The simulated build uses a distinct service name and a root-owned file in place
of live power settings. The matrix exercises bounded sessions, malformed
requests, competing clients, recovery and client replacement. The production
check builds a wheel, installs it into an isolated uv environment, builds
the kit and registers the real daemon. It queries status without requesting
a power change, then removes the daemon. See the [workflow runs](https://github.com/DarkRaiderCB/Wakivo/actions/workflows/macos-helper-validation.yml).

### Sleep after a closed-lid session

The helper checks that it restored `SleepDisabled` from 1 to the recorded
original value of 0 and that recovery finished. Before requesting sleep it
checks the console user, lid and displays twice. It skips the request if
the Mac is open, an external display is online or a reading is unavailable.
It also skips it for a mode change within a running session. The standalone
emergency tool never requests sleep.

The root journal records a pending sleep decision as `sleepDue` when
the helper verifies that it restored the sleep override. The helper
returns status 23 while recovery is incomplete. A failed sleep command
leaves the decision pending across daemon restarts. The decision expires
after 60 seconds to avoid an unexpected sleep much later. Power settings
remain in the journal until restored or superseded by a manual change.

The simulated daemon records sleep decisions for normal release, lost
clients, timeouts and daemon restarts. The live CI build cannot issue
`sleepnow`. The physical tests below cover actual sleep.
Check sleep and wake events separately from the power settings and screen lock.

Upgrade the menu app and native kit together. The updated app keeps the
normal end-of-session sleep check for older kits. Those kits cannot request
sleep on their own after the app crashes.

### Physical validation for 0.2.0

On one Apple silicon laptop running macOS 27.3.1, the menu app kept the
Mac awake with the lid closed. At timer expiry, it requested sleep. With
an external display connected, the display stayed active after expiry.

The initial crash test exposed a gap. Restoring the sleep setting left
the Mac awake for more than seven minutes. With the updated helper, the
final test terminated the menu app six seconds after lid closure. The
helper restored the recorded settings in under a second. The system
recorded software sleep and slept for about 313 seconds. Removing the
helper left no system job, helper directory or pending journal. The AC
and battery settings matched the pre-installation snapshot.

The battery test used temporary thresholds around the current charge.
The thermal test supplied simulated readings only to the menu app and
verified real Low Power Mode changes. These tests did not exercise actual
overheating, logout or reboot. Brightness, keyboard backlight, screen lock,
audio mute and app suspension still need physical verification.

### Real power changes on hosted runners

[The live test](../scripts/macos-trust/live.py) reads the initial values with
`pmset`. The hosted Macs we tested expose neither `SleepDisabled` nor a Low
Power Mode profile. On those machines a CI-only build uses the AC display
timer, changing it from zero to 60 minutes. The native client skips the
dialog for this test. The daemon still checks the console user, temperature
and battery before applying changes.

The test checks the timer and journal after a normal stop, client and daemon
crashes, invalid input and an injected error after a verified timer write.
It checks the original value again after unloading the daemon. A fallback
write cannot turn a failed recovery into a pass. This tests recovery with
real writes. It cannot establish whether the lid or Low Power Mode settings
work on a physical Mac.

## Trust and installation

The native confirmation client owns the XPC connection. Python can request
a session through that client. Any program could launch the same client,
so the dialog must match an action you initiated. Cancel unexpected prompts.
The signed client permits only the approved modes and duration. The helper
accepts no command strings, file paths or restoration values from Python.
It checks for a console user match and critical heat or low battery in
production. The tray app applies its own configurable thresholds.

The administrator trusts the reviewed kit and its build environment. Local
ad-hoc signing provides no publisher identity. Keep the kit protected from
other writers. The installer places executables under a root-owned directory,
pins the installing account and registers a separate system launchd job.
It never runs Python as root. A wheel update cannot replace this job. Remove
the idle helper and review a new kit for each upgrade.

### Menu installation on an evaluation Mac

Choose **Closed-Lid & Battery Saver Setup…** from the menu or from the **Lid closed** or **Battery & heat** tab. Verification checks
file ownership and permissions, checks for a recovery journal and asks the
installed client for status. The installer refuses to replace existing files.
Stop sessions and wait for recovery before removing or upgrading the helper.

The menu trusts the installed Python package, the current account and the
local Apple toolchain. It checks the packaged native sources and scripts
against a digest in that package. This detects inconsistent files. Anyone
who can change the whole package could change the digest as well. The
menu builds as the logged-in user, then passes the staging script and
build digest to macOS for administrator approval. Only the shell operation
runs with elevated privileges. The account requesting installation remains
the helper's client account even if another administrator approves it.

The hosted [GUI lifecycle check](../scripts/macos-trust/gui_cycle.py) uses
the installed wheel and replaces the interactive authorization call with
runner sudo. It exercises the quoted command, install, status, removal
and reinstall. This leaves the real macOS consent dialog untested.

### Manual installation

On a **disposable evaluation machine only**, retain the digest printed by
the trusted build separately from the kit. Set `approved` to that saved
digest. Never recalculate it from the kit at installation time. Capture
the bootstrap from a separately trusted checkout and review the captured
text before authorizing it.

```sh
bootstrap=$(cat scripts/macos-trust/stage.sh)
printf '%s\n' "$bootstrap"
```

The bootstrap copies the client, helper, recovery tool and installer into a root-only
directory. It verifies those copies against the approved digest before
running the installer. Run only the reviewed text.

```sh
sudo /bin/sh -c "$bootstrap" stage "$PWD/wakivo-kit" "$approved"
```

Stop sessions and confirm restoration before removal. Use the installed
root-owned copy with
`sudo /bin/sh /Library/PrivilegedHelperTools/io.wakivo.power/remove.sh remove`.
Removal refuses to discard a pending journal.

CI checks changed kits, rollback on registration and health check failures,
and removal with pending recovery. The simulated tests interrupt a change
between writes and hold a worker past the approval deadline. The watchdog
can revoke approval while a command runs. Restoration still depends on the
command exiting and the system accepting the original settings.

The runner does not test a reboot, the interactive approval dialog,
physical lid events or battery and temperature transitions.
The helper remains experimental. The [system job](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)
is installed separately from the Python app and does not use SMAppService.

## Emergency recovery

Use this only on a Mac where you installed a kit that includes `recover`.
Keep the lid open, connect power and quit Wakivo if possible. The tool
runs independently of Python, the menu app and the daemon. It uses the
same power settings code and root-owned journal as the helper.

First check how many settings the journal records. This command only reads
the installation and journal.

```sh
sudo /Library/PrivilegedHelperTools/io.wakivo.power/recover --status
```

Zero means there are no recorded changes. If the journal was lost, the
tool cannot reconstruct the original settings. It never guesses defaults.

To end the session, restore recorded settings and remove the system helper
and recovery executable, run

```sh
sudo /Library/PrivilegedHelperTools/io.wakivo.power/recover --restore-and-remove
```

The tool stops the system job, checks the journal and reads back each
change. It leaves a setting alone if its value has changed away from the
one Wakivo applied. If recovery fails, the daemon may be offline. Keep the
journal and tool in place, reconnect any missing power source and retry.
If the journal is invalid, stop and inspect the settings manually.
Check `pmset -g` and `pmset -g custom` before closing the lid.

This command leaves the Python package, launcher, user recovery agent and
user preferences in place. It does not restore audio, brightness or paused apps.

## Reproduce the original unprivileged probe

Use a logged-in, non-root macOS account with Command Line Tools, uv and the
project GUI dependencies. The offline wheel check also needs Hatchling in
the uv cache. Run from the repository root. The first two commands create
temporary user jobs, one at a time. Neither installs a login item.

```sh
uv run --no-project scripts/macos-trust/check.py
uv run --no-project scripts/macos-trust/wheel.py
uv run --no-sync python scripts/macos-trust/launcher_check.py
```
