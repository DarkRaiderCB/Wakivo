# Changelog

## 0.2.0 (unreleased)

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
