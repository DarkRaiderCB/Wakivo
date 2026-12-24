# Changelog

## 0.3.3

- Wakivo leaves display and keyboard brightness to macOS when you close and reopen the lid. Older pending brightness changes can still be restored.
- Clicking **Allow session** now dismisses the macOS approval window and lets the session start. Wakivo reports an early client exit separately from a recovery problem.
- Choose **Keep awake without a timer** in the menu. In **Session settings → Session length**, set the helper limit from 1 to 12 hours. The default is 4 hours. Sessions without helper features have no approval limit.
- Wakivo checks the installed helper on launch. Choose **Update Helper…** to review removal and reinstallation, or **Later** to keep a reminder in the menu. Users without a helper see no update prompt.
- If you already installed the helper, update it to get the window fix and longer approvals. Each step requires administrator approval.

## 0.3.2

- The menu gives selected timer buttons and End session enough room for their labels.
- The macOS approval window closes immediately after Allow or Cancel. Cancelling lets you try again immediately.
- Approval prompts show durations in hours, minutes and seconds. The menu explains the four-hour approval limit for protected sessions without a timer.
- The default timer button now shows the full duration, including extra seconds.
- To update the approval window, end your session and wait for recovery. After upgrading Wakivo, open **Closed-Lid & Battery Saver Setup**, uninstall the helper and install it again.

## 0.3.1

- The macOS menu stays open while you set a timer, change the duration, toggle the display or end a session. You can enter a custom duration directly in the panel.
- Session settings now verify the helper before enabling closed-lid wake, automatic Low Power Mode and heat protection. Both settings tabs offer installation when the helper is missing.
- Wakivo checks the helper before starting a saved session that needs it. Ordinary timers and the low-battery stop setting still work without the helper.

## 0.3.0

- On macOS, `wakivo-gui` creates and opens Wakivo.app. Run it again after upgrading to refresh the launcher. Existing sessions should be stopped before upgrading.
- Show a full-screen countdown or stopwatch across connected displays. Click anywhere or press Escape to return to work. For privacy, use **Lock Mac & Keep Awake** and confirm the lock screen appears.
- Find timer, lid, battery, heat and app controls in separate settings tabs. The menu now explains how to enable the full-screen timer.
- Use **Closed-Lid & Battery Saver Setup** to install, check or remove the experimental helper. Installation requires Apple’s Command Line Tools and explicit administrator approval. The locally signed launcher does not verify the publisher. Review the [trust and installation notes](docs/macos-helper-validation.md#trust-and-installation) before use.
- **Check for updates** now checks PyPI when clicked. This fixes a failed lookup when a published version has no GitHub release.

## 0.2.0

### macOS sessions

- Set a default timer, enter a custom duration and check for updates from the menu bar.
- Use `wakivo gui` to start, extend, inspect or stop ordinary sessions. For sessions that require privileged power changes, the CLI can only show status.
- Choose lid actions for screen locking, display and keyboard brightness, audio mute and selected apps. Review the [hardware testing limits](docs/macos-helper-validation.md#physical-validation-for-020) before relying on them.

### Experimental power controls

- Opt in to closed-lid sleep prevention and Low Power Mode. Battery and thermal safeguards can reduce power use or stop a session.
- A separately installed native helper restores recorded settings after interruptions. It can request sleep after a closed-lid session ends, including when the app crashes. An administrator can use the standalone recovery tool if the app is unavailable.
- Replacing a protected timer requires fresh approval. The helper retries incomplete recovery and limits delayed sleep requests to one minute.

### Upgrading

Ordinary idle holds require no helper. Installing or upgrading the Python package does not install or replace a system service. If you tested a previous helper, follow the [helper upgrade and removal instructions](docs/macos-helper-validation.md#trust-and-installation). Wait for recovery to finish before uninstalling.
