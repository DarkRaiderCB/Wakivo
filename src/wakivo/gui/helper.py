"""Interactive helper management. No CLI or socket entry point."""
import subprocess
from concurrent.futures import ThreadPoolExecutor

from ..native import setup

SETUP_LABEL = "Closed-Lid & Battery Saver Setup…"


def run(operation, title):
    """Keep the native event loop responsive during compilation and authorization."""
    from AppKit import NSAlert, NSApplication, NSProgressIndicator, NSProgressIndicatorStyleSpinning
    from Foundation import NSTimer, NSRunLoop, NSRunLoopCommonModes

    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_("Please wait. macOS will ask for permission if needed.")
    spinner = NSProgressIndicator.alloc().initWithFrame_(((0, 0), (24, 24)))
    spinner.setStyle_(NSProgressIndicatorStyleSpinning)
    spinner.startAnimation_(None)
    alert.setAccessoryView_(spinner)
    button = alert.addButtonWithTitle_("Working…")
    button.setEnabled_(False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(operation)

        def poll(timer):
            if job.done():
                NSApplication.sharedApplication().stopModal()

        timer = NSTimer.timerWithTimeInterval_repeats_block_(0.15, True, poll)
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        try:
            alert.runModal()
        finally:
            timer.invalidate()
        return job.result()


def choose(title, text, *buttons):
    from AppKit import NSAlert, NSAlertFirstButtonReturn, NSApplication
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(text)
    for button in buttons:
        alert.addButtonWithTitle_(button)
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    return alert.runModal() - NSAlertFirstButtonReturn


def offer_update(active):
    if active():
        return
    choice = choose("Update the Wakivo helper?",
                    "Your installed helper is older than this version of Wakivo. "
                    "Update it for the latest closed-lid and battery features. "
                    "Setup removes the old helper, then installs the new one. "
                    "macOS will ask for administrator approval for each step.",
                    "Later", "Update Helper…")
    if choice == 1 and not active():
        manage(active, updating=True)


def manage(active, *, updating=False):
    removed = False
    try:
        while True:
            if updating and not removed:
                state = run(lambda: setup.status(check_update=True), "Checking for a helper update…")
                if state != setup.OUTDATED or active():
                    choose("Helper update paused", state, "Done")
                    return
                if not run(setup.tools_available, "Checking Apple’s Command Line Tools…"):
                    raise setup.ToolsRequired()
                state = setup.READY
            else:
                state = run(setup.status, "Checking the sleep and battery helper…")
            if removed and state != setup.ABSENT:
                choose("Helper update paused", state, "Done")
                return
            if state not in (setup.ABSENT, setup.READY) or active():
                reason = "End your session before installing or removing the helper." if active() else ""
                choose("Sleep and battery helper", (state + "\n" + reason).strip(), "Done")
                return
            install = state == setup.ABSENT
            action = "install" if install else "remove"
            label = "Install" if install else "Uninstall"
            description = (
                "Install this helper to keep your Mac awake with the lid closed or use Low Power Mode. Ordinary timers work without it. Requires Apple’s "
                "Command Line Tools. This experimental helper is built locally from "
                "your Wakivo package without a verified publisher signature."
                if install else
                "The helper responds for this account. To upgrade it, uninstall first, "
                "then install again. Ordinary timers work without it."
            )
            choice = 2 if updating else choose("Sleep and battery helper · " + state, description,
                            "Done", "Check again", label + "…")
            if choice == 1:
                continue
            if choice != 2:
                return
            details = (
                "Wakivo will build and verify the files, then ask macOS to install a "
                "background service as administrator. It can change sleep and Low Power "
                "Mode for approved sessions. These changes may survive a crash. "
                "Only continue if you trust this installation and build environment."
                if install else
                "macOS will request administrator access to remove the service and "
                "its files. Your session preferences will stay. Pending recovery blocks removal."
            )
            if updating:
                details += (" Cancelling leaves the helper uninstalled. You can install it later from Setup."
                            if install else " Next, Wakivo will ask you to install the updated helper.")
            if choose(label + " the sleep and battery helper?", details, "Cancel", label) != 1 or active():
                return
            result = run(lambda: setup.apply(action), "Installing the sleep and battery helper…" if install
                         else "Removing the sleep and battery helper…")
            if updating and not install:
                removed = True
                continue
            choose("Sleep and battery helper", result if install else "Uninstalled", "Done")
            return
    except setup.ToolsRequired:
        if choose("Apple’s Command Line Tools required",
                  "Open Apple’s installer to get the compiler. Once it finishes, "
                  "return to setup and choose Install again.",
                  "Cancel", "Open Apple Installer…") == 1:
            try:
                subprocess.run(["/usr/bin/xcode-select", "--install"], check=True,
                               capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                choose("Could not start Apple’s installer",
                       "Check Software Update for Command Line Tools.", "Done")
    except setup.SetupError as error:
        choose("Sleep and battery helper", str(error), "Done")
    except (OSError, subprocess.SubprocessError):
        choose("Sleep and battery helper", "Could not complete setup. Check Apple’s Command Line Tools "
               "and verify helper status before retrying.", "Done")
