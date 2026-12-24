<img src="https://raw.githubusercontent.com/DarkRaiderCB/Wakivo/main/docs/wakivo.png" alt="" width="96">

# wakivo

[![CI](https://github.com/DarkRaiderCB/Wakivo/actions/workflows/ci.yml/badge.svg)](https://github.com/DarkRaiderCB/Wakivo/actions/workflows/ci.yml)

Keep your machine awake while your work runs. Then let it sleep again.

Built for the case where you start something long (an agentic coding session, a training run, a big build), walk away from your desk, and come back to find the machine went to sleep half way through.

```sh
wakivo -- uv run train.py     # stay awake until the command exits
wakivo --pid 41823            # stay awake until that process exits
wakivo 2h                     # stay awake for two hours
wakivo                        # stay awake until Ctrl-C
```

`wakivo` exits with the wrapped command's own exit code, so it drops into scripts and CI without changing their behaviour.

## Install

```sh
uv tool install wakivo --python 3.13            # the CLI
uv tool install "wakivo[gui]" --python 3.13     # and the menu bar app
```

`pipx install` works the same way. Requires Python 3.13+.

## Menu bar app

On macOS, run `wakivo-gui` once to create and open `~/Applications/Wakivo.app`.
You can then launch Wakivo from Finder. This step requires no administrator
access and leaves the optional sleep and battery helper untouched.

`wakivo-gui` puts a cup in the menu bar (macOS) or notification area
(Windows), for when you would rather not open a terminal.

```
● Awake, 1h 30m left
──────────────────────
15m  ·  30m  ·  1h  ·  2h  ·  4h
Keep awake without a timer
End session
──────────────────────
☑ Also keep the display on
Quit Wakivo
```

Two modes, on purpose. Binding a hold to a particular process means knowing
which process, and anyone who does is already served by `wakivo --pid`, so
the GUI has no picker to misunderstand. The icon is filled while a hold is
active and outlined when it is not, so "is it on?" needs no click.

### macOS sessions

Click the cup once to choose a timer and turn on **Also keep the display on**.
The panel stays open while you change the duration, toggle the display or
end the session. Click outside to dismiss it. Settings, setup, locking and
the full-screen timer open separately.

Select **Also keep the display on** and start a session. Choose **Show
full-screen countdown** for a timed session. If you choose **Keep awake without
a timer**, use **Show full-screen stopwatch** to see elapsed time. Click anywhere
or press **Esc** to return to your desktop. Closing the full-screen timer
leaves the session running. It does not lock your Mac.

For security, start a session and choose **Lock Mac & Keep Awake**.
This asks macOS to lock using a private API. Check that the lock screen
appears before leaving, or press **Control + Command + Q** yourself.
The session can still expire while locked.

In **Session settings → Battery & heat**, leave both percentages blank to use 40% and
10% in closed-lid mode. With closed-lid mode off, blank disables each threshold.

Choose **Keep awake for 1h** for one hour, or change the default in **Session settings**.
Enter a duration such as `1d 2h 30m` and click **Start custom**. To control
the running menu app from the same macOS account, use

```sh
wakivo gui start          # use the saved default
wakivo gui start 2h       # replace the current session
wakivo gui extend 30m     # add time to the running timer
wakivo gui status
wakivo gui stop
```

**Check for updates** compares your installed version with the latest
release on PyPI when you click it. Wakivo never downloads an installer.

### Experimental closed-lid sessions on macOS

All lid and power options start off. Ordinary idle holds need no setup.
The **Lid closed** and **Battery & heat** tabs verify the helper while open.
Choose **Install Helper…** to enable closed-lid wake, automatic Low Power
Mode and heat protection. These controls stay disabled until verification
succeeds. You can set the battery percentage for ending a session, lock,
mute, dim and pause apps without the helper.
When the settings require privileged power changes, use the menu app to
start, extend or stop sessions. The CLI can only show status.

**Keep the Mac ventilated and out of bags.** Preventing sleep changes a
system-wide setting that can survive a crash. Test a short session at your
desk before relying on it. Hardware and crash testing is still in progress.

#### Set up closed-lid use and battery saving

On a disposable test Mac, stop any session and choose **Closed-Lid & Battery Saver Setup…**
from the cup menu. You can also open setup from **Lid closed** or **Battery & heat** in **Session settings**. The
window checks the service for your account. Choose **Install…**, review
the permissions and confirm. Wakivo builds the files locally with Apple’s
Command Line Tools. If missing, choose **Open Apple Installer…**, finish
setup and retry. macOS asks for administrator authorization. Wait for
**Installed and responding** before starting a protected session.

When Wakivo starts, it checks the installed helper locally. If the helper is
outdated, choose **Update Helper…** to review removal and installation, or
**Later** to be reminded on the next launch. The **Helper out of date** button
stays at the bottom of the cup menu until you update or remove the helper. Wakivo waits for sessions and
pending helper recovery to finish. Each step requires administrator approval.

Use **Check again** to refresh status. To upgrade manually, stop all sessions and
wait for recovery, choose **Uninstall…**, then install again from your
updated copy of Wakivo. Remove the helper before uninstalling the app.
Cancel any unexpected administrator prompt.

The wheel includes native source. A developer can build a reviewable kit
from a trusted checkout with Apple's Command Line Tools and
`uv run python -m wakivo.native ./wakivo-kit`. Building it requires no
administrator access. Installing the wheel or launcher alone leaves the helper untouched.

The optional helper changes system sleep and Low Power Mode. A separate
native client asks for confirmation each time it requests a new session.
Replacing a protected timer starts a new session and requires fresh approval.
In **Session settings → Session length → Keep awake without a timer → Max time with helper**, choose 1 to 12
whole hours (default 4). To use more than 4 hours with an older helper,
uninstall and reinstall it after upgrading Wakivo. A protected session
ends at the earlier of its timer or approval limit. Start a new session
to approve more time. Battery and heat safeguards can end a session sooner.

**Keep awake without a timer** has no Wakivo time limit when no helper features
are enabled, even if the helper is installed. Ordinary sessions prevent idle
sleep and cannot override sleep on lid closure. Wakivo adds no sudoers rule.

The [validation notes](docs/macos-helper-validation.md) describe the
administrator step, the trust assumptions and what remains untested.
Use a disposable machine for evaluation.

#### What to expect

- Select **Keep my Mac awake with the lid closed** in **Session settings → Lid closed**.
  Start a session with the lid open. Wait for the menu to show **Awake**
  and check for warnings before closing it.
- Closed-lid mode enables heat protection. On battery, a zero threshold
  uses the defaults of 40% for Low Power Mode and 10% to stop. Enter other
  percentages to override them. Outside closed-lid mode, zero disables a
  threshold. Serious heat requests Low Power Mode until temperature returns
  to normal or the session ends. Critical heat ends the session.
- Wakivo listens for power events and checks again about every two seconds.
  An external display or an unknown display state suppresses lid actions.
  After restoring its own sleep override, the updated system helper can
  request sleep even if the menu app crashed. It requires a closed lid,
  the same console user and only the built-in display online. If it cannot
  verify these conditions, the Mac may stay awake. Updating the Python
  package alone leaves the installed helper unchanged.
- Locking checks the macOS return code. Use macOS's own lock settings
  for security. Opening the lid leaves the screen locked. Dimming uses
  open-lid samples and private APIs. Wakivo limits display changes to
  macOS 26 and 27 and checks keyboard method signatures before use.
- Muting requires a writable mute control. Reconnect the original output
  if audio restoration is pending. Wakivo tracks each output separately.
- Enter comma-separated bundle IDs under **Pause bundle IDs**.
  **Protect bundle IDs** wins on overlap. Wakivo pauses only eligible
  foreground apps in `/Applications` or `~/Applications` owned by your
  account. It excludes system apps, Docker and several developer tools.
  Avoid pausing apps with unsaved work.

#### Recovery and removal

The system helper restores settings when its client disconnects, stops
checking in for 12 seconds or reaches the approved deadline. It retries
incomplete restores after restart. It keeps a separate root-owned journal
in `/Library/PrivilegedHelperTools/io.wakivo.power/pending.json`.
If a power profile is missing or macOS rejects a sleep request, the helper
keeps the sleep decision for up to one minute after restoring the sleep
override. It rechecks the lid, displays and console user before retrying.
Restoring power settings can continue beyond that minute. If Wakivo warns
that sleep is unconfirmed, check the Mac before putting it in a bag.

For user-level changes such as muting audio, Wakivo registers
`~/Library/LaunchAgents/io.wakivo.recovery.plist`. This agent retries
restoration once a minute while you are logged in. It needs the installed
Python environment. It does not monitor heat or battery after a crash.

If a warning remains, reopen Wakivo and check the affected settings.
Keep `~/Library/Application Support/wakivo/pending.json` intact.
A stalled power command can delay recovery. Wakivo also leaves an
unconfirmed app pause for manual inspection. Check the app's identity
and state before resuming it. Verify system sleep with `pmset -g` and
power profiles with `pmset -g custom`.

**Wait for both journals to clear before removing anything.** Quit the
menu app. `wakivo-gui --uninstall` removes the user launcher and recovery
agent. The native helper has a separate administrator removal step.

If the app or helper stops working, use the [standalone emergency
tool](docs/macos-helper-validation.md#emergency-recovery). It can restore
recorded system power changes and remove the helper without Python.

### Launching it without a terminal

```sh
wakivo-gui --install       # create the launcher without opening it
wakivo-gui --uninstall
```

On macOS, `wakivo-gui` opens the existing app or builds it when needed.
Use `--install` to rebuild it explicitly. When Wakivo replaces a launcher, it
keeps the previous copy under `~/Applications/.wakivo-previous-*/Wakivo`.
On Windows, `--install` creates a Start menu shortcut.

### Upgrading and removing the macOS app

Stop active sessions, wait for recovery to finish and quit the menu app.
To upgrade the GUI tool and refresh its launcher, run

```sh
uv tool upgrade wakivo
wakivo-gui
```

To remove the app, run `wakivo-gui --uninstall` first. If it reports
pending recovery, keep the tool installed until restoration finishes.
If Wakivo cannot confirm the agent has unloaded, it keeps the agent file.
Retry removal from the logged-in account before removing the Python tool.
After the launcher and recovery agent are gone, run `uv tool uninstall wakivo`.
This keeps your preferences. For a CLI-only installation, only the
`uv tool` commands apply.

The optional [system helper](docs/macos-helper-validation.md) has its own
upgrade and removal steps.

### Launcher signing

On macOS, the copied Python executable gets a verified local ad-hoc signature
with Wakivo's own identifier. It needs no Apple developer certificate. This
signs the executable; it does not seal the whole bundle or notarize the app
for distribution. The launcher uses your existing Python installation and
packages.

**macOS and Windows only.** Linux keeps the CLI: GNOME removed system tray
support years ago, so a tray icon needs a shell extension the user has to
install first. `wakivo-gui` says so and exits rather than half-working.

## Options

| Flag | Effect |
| --- | --- |
| `-d`, `--keep-display` | Also keep the display on. Off by default; the screen still sleeps. Not yet supported on Linux, where it is refused rather than silently ignored. |
| `-q`, `--quiet` | Suppress status output. |
| `--pid PID` | Release when this process exits. |

Durations accept `90s`, `20m`, `2h`, `1h30m`, or a bare number of seconds.

## Scope

wakivo prevents **idle sleep**: the machine suspending because you stopped
touching it. That is the failure that interrupts a long task. The table describes default holds.

| Behaviour | Held off? |
| --- | --- |
| Idle system sleep / suspend | **Yes**, the entire point |
| Screen blanking | No by default; `-d` on macOS and Windows |
| Session lock / password prompt | No |
| Closing the lid | **No** |
| Suspend at critical battery | **No** |
| Deliberate sleep (`systemctl suspend`, menu, ⌘⌥⏏) | Allowed on macOS and Windows; refused on Linux where the stronger hold is permitted |

A blanked, locked screen with your job still running is the *intended*
outcome, not a failure. It is why screen-off is the default rather than `-d`.
Neither blanking nor locking stops a running process.

Two of those rows are worth explaining, because they surprise people:

**Closing the lid normally sleeps the machine.** The macOS menu app
offers an optional system-wide override described above.

**A critical battery still sleeps the machine.** UPower on Linux, and the
equivalent elsewhere, suspends or hibernates directly at critical charge and
ignores every inhibitor by design. You cannot inhibit your way out of a dying
battery, and shouldn't be able to.

## Design

Two independent axes:

- **`backends/`**: *how* the hold is taken, per platform. macOS uses IOKit
  power assertions via `ctypes`; Windows uses `SetThreadExecutionState` on a
  dedicated parked thread, because the flag is per-thread and evaporates when
  the setting thread exits; Linux takes a systemd-logind inhibitor, plus
  GNOME's own session inhibitor when running inside a GNOME session.
- **`triggers/`**: *when* the hold is released: a command exiting, a pid dying,
  a timer, or an interrupt.
- **`session.py`**: a hold that can be started and stopped rather than waited
  out. The CLI runs to completion; the menu bar app needs to acquire and
  return, then release later. Both drive the same backends and triggers.

Any trigger composes with any backend, so a new release condition is a new file
rather than a change to the wakelock code.

The OS drops each backend hold on process death, including `SIGKILL`.
The optional macOS session settings have a separate recovery path.

### Why Linux drives a subprocess

macOS and Windows call the platform API directly rather than shelling out to
`caffeinate`. A child process is one more thing that can outlive us still
holding the hold.

logind is genuinely different. Its inhibitor is handed out as a *file
descriptor* over D-Bus, so taking it in-process means implementing D-Bus fd
passing. `systemd-inhibit` is the canonical client for that, so the Linux
backend runs it as a child and uses `PR_SET_PDEATHSIG` to keep the guarantee:
the kernel kills the helper the moment `wakivo` dies, so the descriptor is
dropped however we exit. Taking the fd directly would remove the child
entirely and is worth doing later.

### Two holds on Linux, not one

A logind inhibitor alone does not stop GNOME. Measured on Debian/GNOME with a
60-second idle timeout, journal markers either side of the hold:

```
18:51:41  CONTROL START
18:52:41  will suspend now      <- 60s, control valid
18:54:26  HOLD START
18:56:18  will suspend now      <- 112s, suspended mid-hold
18:59:31  HOLD END
```

wakivo was holding `sleep:idle` in **block** mode throughout, strong enough
that `systemctl suspend` was refused outright, and `gsd-power` suspended the
machine anyway. GNOME runs its own idle policy against its own session
inhibitors, which live on the session bus and are entirely separate from
logind's. Adding `gnome-session-inhibit` fixed it: the same run now reaches
`HOLD END` with no suspend in between.

So inside a GNOME session wakivo takes both: the logind inhibitor, which
governs headless and non-GNOME systems, and `gnome-session-inhibit`, which is
the one GNOME actually consults. Neither subsumes the other: a Debian server
has no `gnome-session` at all.

The logind hold tries `--what=idle:sleep` first and falls back to `idle`.
Blocking `sleep` also stops `Suspend()` calls, covering desktops whose power
daemon hasn't been measured here, but it needs the
`org.freedesktop.login1.inhibit-block-sleep` polkit action, which is denied
without an active seat session, so headless servers and CI runners are refused
outright. Blocking `idle` is granted broadly and covers logind's own
`IdleAction`, which is exactly what governs those machines.

Where the stronger hold is permitted, a deliberate `systemctl suspend` is
refused while wakivo runs. That differs from macOS, where
`PreventUserIdleSystemSleep` leaves intentional sleep alone.

The GNOME hold inhibits `suspend` only, deliberately not `idle`: GNOME's idle
inhibitor also suppresses screen blanking and locking, and screen-off is
wakivo's default.

## Status

macOS, Windows and Linux all pass in CI, each asserting against its own power
tooling (`pmset -g assertions`, `powercfg /requests`, `systemd-inhibit
--list`) that the hold is visible to the OS and is reclaimed when the process
is killed outright.

Beyond CI, all three have been verified on real hardware the only way that
counts: shorten the idle timeout to one minute, confirm with a control run
that the machine *does* sleep, then hold for four minutes and confirm it
doesn't.

| Platform | Control confirmed by | Result |
| --- | --- | --- |
| macOS | `pmset -g log` idle sleep entries | stayed awake |
| Windows | Kernel-Power Event 42 | stayed awake |
| Debian / GNOME | journal markers around the hold | stayed awake |

Two honest limits on what CI itself proves:

- No CI runner ever idles into sleep, so CI shows the platform *accepts the
  hold and reports it*, not that the machine stays awake. That part is only
  verifiable by hand.
- Linux runs on `ubuntu-latest`, a headless systemd VM with no seat session.
  It covers the logind path and the fallback to an idle-only hold, but never
  reaches the GNOME branch, which is exactly where the bug above lived.
  Desktop coverage is manual.

`--keep-display` is unimplemented on Linux; it needs the DE-specific
screensaver interfaces, and is refused rather than silently ignored.

## Development

```sh
uv sync
uv run pytest
```

The backend tests take a real wakelock and assert the OS can see it, so they
catch a broken `ctypes` signature before a user does. On macOS one of them
`SIGKILL`s a child holding an assertion and checks the kernel reclaimed it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), particularly the crash-safety
invariant, and how to verify a change to a platform backend.

## Licence

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
