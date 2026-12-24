"""A per-user LaunchAgent retries pending restores when the monitor loses its lock."""
import json
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from . import mac, power
from .instance import lock_path
from .policy import Policy, plan, reconcile

ROOT = lock_path().parent
JOURNAL = ROOT / "pending.json"
PREFS = ROOT / "settings.json"
LABEL = "io.wakivo.recovery"
AGENT = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")


def install_agent():
    import wakivo
    import objc

    roots = [str(Path(m.__file__).resolve().parent.parent) for m in (wakivo, objc)]
    code = f"import sys; sys.path[:0]={roots!r}; from wakivo.gui.recovery import recover; recover()"
    data = plistlib.dumps(dict(Label=LABEL, StartInterval=60, RunAtLoad=True,
                                ProgramArguments=[sys.executable, "-S", "-c", code]))
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + LABEL
    loaded = subprocess.run(["/bin/launchctl", "print", target], timeout=5,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if AGENT.exists() and AGENT.read_bytes() == data and loaded:
        return
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    if loaded:
        mac.output("/bin/launchctl", "bootout", target)
    temporary = AGENT.with_suffix(".plist.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, AGENT)
    mac.output("/bin/launchctl", "bootstrap", domain, str(AGENT))


def remove_agent():
    if JOURNAL.exists():
        raise OSError("Restore pending settings before uninstalling")
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{LABEL}"

    def launch(action, name):
        try:
            return subprocess.run(["/bin/launchctl", action, name], timeout=5,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired as error:
            raise OSError("Recovery agent check timed out") from error

    missing = launch("print", f"{target}.absent.{os.getpid()}")
    if missing <= 0 or launch("print", domain):
        raise OSError("Cannot verify the login session")
    state = launch("print", target)
    if state == 0:
        if launch("bootout", target):
            raise OSError("Could not unload the recovery agent")
        state = launch("print", target)
    if state != missing or launch("print", domain):
        raise OSError("Recovery agent removal unconfirmed")
    if JOURNAL.exists():
        raise OSError("Restore pending settings before uninstalling")
    AGENT.unlink(missing_ok=True)


def acquire():
    import fcntl
    ROOT.mkdir(parents=True, exist_ok=True)
    handle = (ROOT / "recovery.lock").open("a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise
    return handle


def restore_pending(handle, active):
    # Request sleep only for a sleep override that we owned. Never sleep a
    # docked or reopened Mac, or one running a replacement session.
    pending = json.loads(JOURNAL.read_text()) if JOURNAL.exists() else {}
    owned = isinstance(pending, dict) and pending.get("sleep") == [0, 1]
    if owned:
        try:
            owned = mac.setting("sleep") == 1
        except Exception:
            owned = False
    errors = reconcile(JOURNAL, {}, mac.setting, mac.setting)
    if owned and "sleep" not in errors and not active():
        mac.sleep_if_closed()
    if errors:
        raise OSError("Incomplete restoration")


def recover():
    if not JOURNAL.exists():
        return
    try:
        with acquire() as handle:
            restore_pending(handle, lambda: False)
    except BlockingIOError:
        return
    except Exception:
        mac.output("/usr/bin/osascript", "-e",
                   'display notification "Restoration incomplete. Open Wakivo." with title "Wakivo"')


class Monitor:
    def __init__(self, app):
        self.app = app
        self.hot = self.locked = False
        self.handle = None
        self.retry = 0
        self.lease = power.Lease()
        self.owned_sleep = False
        self.samples = {}

    def restore(self):
        try:
            self.restore_user_settings()
        finally:
            owned, self.owned_sleep = self.owned_sleep, False
            native_release = self.lease.close()
            if owned and not native_release and not self.app._is_active() and mac.setting("sleep") == 0:
                mac.sleep_if_closed()

    def restore_user_settings(self):
        self.locked = False
        self.samples = {}
        if not self.handle and not JOURNAL.exists():
            return
        with self.handle or acquire() as handle:
            self.handle = None
            restore_pending(handle, self.app._is_active)

    def step(self, p, active):
        if not active or p == Policy():
            if self.hot and mac.sample(Policy()).heat == 0:
                self.hot = False
            self.restore()
            return
        sample = mac.sample(p)
        effects, self.hot, reason = plan(p, sample, self.hot)
        if reason:
            self.app._controller.stop()
            self.app.warn(reason)
            self.restore()
            return
        starting = p.closed and not self.lease.child
        initially_enabled = starting and mac.setting("sleep") == 0
        if power.scope(p) or self.lease.child:
            try:
                self.lease.update(p, effects, self.app._controller)
            except power.ApprovalCancelled:
                self.app._controller.stop()
                self.restore()
                return
            if p.closed and not self.app.power_ready:
                if mac.setting("sleep") != 1:
                    raise OSError("Sleep override unconfirmed")
                self.owned_sleep = initially_enabled
                self.app.power_ready = True
                self.app._refresh()
        if not sample.away:
            self.locked = False
        if "lock" in effects and not self.locked:
            try:
                mac.lock_screen()
            except Exception as error:
                self.app.warn("Screen lock failed. Lock your Mac manually.")
                raise OSError("Screen lock failed") from error
            self.locked = True
        desired = mac.targets(effects - {"dark"}, p)
        if "mute" in effects and not any(k.startswith("mute:") for k in desired):
            self.app.warn("This audio output could not be muted.")
        if not p.dark:
            self.samples.clear()
        elif not sample.lid:
            self.samples = mac.brightness_samples()
        elif "dark" in effects:
            if not self.samples:
                self.app.warn("Open the lid so Wakivo can check screen brightness before dimming.")
            desired.update(dict.fromkeys(self.samples, 0))
        if desired and not self.handle:
            self.handle = acquire()
            if JOURNAL.exists():
                self.restore()
                return
            install_agent()
        if self.handle:
            def apply(key, value):
                if key in desired and not self.app._is_active():
                    raise OSError("Session ended")
                mac.setting(key, value)

            if reconcile(JOURNAL, desired, mac.setting, apply, samples=self.samples):
                raise OSError("Change failed")

    def run(self):
        from Foundation import NSAutoreleasePool
        try:
            while not self.app._stopping.is_set():
                pool = NSAutoreleasePool.alloc().init()
                try:
                    active = self.app._is_active()
                    if time.monotonic() >= self.retry:
                        self.step(self.app.policy, active)
                    elif active and self.app.policy != Policy():
                        self.app._controller.stop()
                except power.SessionChanged:
                    self.app.changed.set()
                except Exception as error:
                    self.app._controller.stop()
                    if isinstance(error, power.RecoveryPending):
                        self.app.warn("Check your Mac. Sleep or settings restoration is unconfirmed.")
                    elif isinstance(error, power.ClientStartFailed):
                        self.app.warn(f"Session did not start. {error}. Check helper setup.")
                    elif str(error) != "Screen lock failed":
                        self.app.warn("Session ended. Check your session settings and helper setup.")
                    self.retry = time.monotonic() + 60
                    try:
                        self.restore()
                    except Exception:
                        self.app.warn("Retrying changes to restore your previous settings…")
                finally:
                    del pool
                self.app.changed.wait(2)
                self.app.changed.clear()
        finally:
            try:
                self.restore()
            except Exception:
                self.app.warn("Retrying changes to restore your previous settings…")
