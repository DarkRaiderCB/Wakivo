"""Interactive helper management. No CLI or socket entry point."""
import subprocess
from concurrent.futures import ThreadPoolExecutor

from ..native import setup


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


def manage(active):
    try:
        while True:
            state = run(setup.status, "Verifying Power Helper…")
            if state not in (setup.ABSENT, setup.READY) or active():
                reason = "Stop your session before making changes." if active() else ""
                choose("Power Helper", (state + "\n" + reason).strip(), "Done")
                return
            install = state == setup.ABSENT
            action = "install" if install else "remove"
            label = "Install" if install else "Uninstall"
            description = (
                "Optional for closed-lid wake and Low Power Mode. Requires Apple’s "
                "Command Line Tools. This experimental helper is built locally from "
                "your Wakivo package without a verified publisher signature."
                if install else
                "The helper responds for this account. To upgrade it, uninstall first, "
                "then install again. Ordinary timers work without it."
            )
            choice = choose("Power Helper · " + state, description,
                            "Done", "Verify again", label + "…")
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
            if choose(label + " Power Helper?", details, "Cancel", label) != 1 or active():
                return
            result = run(lambda: setup.apply(action), "Setting up Power Helper…" if install
                         else "Removing Power Helper…")
            choose("Power Helper", result if install else "Uninstalled", "Done")
            return
    except setup.ToolsRequired:
        if choose("Apple’s Command Line Tools required",
                  "Open Apple’s installer to get the compiler. Once it finishes, "
                  "return to Power Helper and choose Install again.",
                  "Cancel", "Open Apple Installer…") == 1:
            try:
                subprocess.run(["/usr/bin/xcode-select", "--install"], check=True,
                               capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                choose("Could not start Apple’s installer",
                       "Check Software Update for Command Line Tools.", "Done")
    except setup.SetupError as error:
        choose("Power Helper", str(error), "Done")
    except (OSError, subprocess.SubprocessError):
        choose("Power Helper", "Could not complete setup. Check Apple’s Command Line Tools "
               "and verify helper status before retrying.", "Done")
