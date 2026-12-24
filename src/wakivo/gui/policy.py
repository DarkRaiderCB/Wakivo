"""Session policy and write-ahead restoration, independent of macOS APIs."""
import json
import os
from dataclasses import dataclass, field
from tempfile import NamedTemporaryFile



MAX_APPROVAL_HOURS = 12


@dataclass(frozen=True)
class Policy:
    closed: bool = False
    eco_lid: bool = False
    eco_at: int = 0
    stop_at: int = 0
    thermal: bool = False
    lock: bool = False
    mute: bool = False
    freeze: str = ""
    protect: str = ""

    # A duration alone must not activate monitoring or request a helper.
    approval_hours: int = field(default=4, compare=False)

    @classmethod
    def from_saved(cls, values):
        # Retire the old combined brightness toggle without losing other settings.
        options = {**values}
        options.pop("dark", None)
        return cls(**options)

    def __post_init__(self):
        if type(self.approval_hours) is not int or not 1 <= self.approval_hours <= MAX_APPROVAL_HOURS:
            raise ValueError(f"Choose an approval limit from 1 to {MAX_APPROVAL_HOURS} hours.")
        for key, value in vars(self).items():
            if key == "approval_hours":
                continue
            if key in ("eco_at", "stop_at"):
                if type(value) is not int or not 0 <= value <= 100:
                    raise ValueError("Battery thresholds must be 0–100")
            elif key in ("freeze", "protect"):
                if not isinstance(value, str):
                    raise ValueError("Expected bundle identifiers")
            elif type(value) is not bool:
                raise ValueError("Invalid option")


@dataclass(frozen=True)
class Reading:
    lid: bool
    battery: int | None
    heat: int
    docked: bool | None = False
    on_battery: bool = True

    @property
    def away(self):
        return self.lid and self.docked is False


def plan(p, sample, hot):
    eco_at = p.eco_at or (40 if p.closed else 0)
    stop_at = p.stop_at or (10 if p.closed else 0)
    thermal = p.closed or p.thermal
    battery = sample.battery if sample.on_battery else None
    hot = thermal and (sample.heat >= 2 or (hot and sample.heat > 0))
    if thermal and sample.heat >= 3:
        return set(), hot, "Critical temperature"
    if battery is not None and battery < stop_at:
        return set(), hot, "Low battery"
    effects = {"sleep"} if p.closed else set()
    if hot or (sample.away and p.eco_lid) or (
        battery is not None and battery < eco_at
    ):
        effects.add("eco")
    if sample.away:
        effects.update(k for k in ("lock", "mute", "freeze") if getattr(p, k))
    return effects, hot, None


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        json.dump(data, out, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def reconcile(path, desired, read, write):
    """Retry pending restores independently. Never overwrite a saved original."""
    pending = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(pending, dict) or any(
        not isinstance(entry, list) or len(entry) != 2 for entry in pending.values()
    ):
        raise ValueError("Invalid recovery journal")
    errors = []
    # A stopped process is only ours to resume after we confirmed SIGSTOP.
    # An interrupted prepare step requires inspection if the app is stopped.
    for key, (original, applied) in pending.items():
        if key.startswith("app:") and (original is not False or
                                       (applied is not True and applied is not None)):
            raise ValueError("Invalid pause record")
    for key in sorted(pending, key=lambda k: k == "sleep"):
        if key in desired:
            continue
        original, applied = pending[key]
        try:
            if key.startswith("app:") and applied is None and read(key):
                errors.append(key)
                continue
            # Respect a subsequent manual change.
            if read(key) == applied:
                write(key, original)
                if read(key) != original:
                    raise OSError("Restore not confirmed")
        except Exception:
            errors.append(key)
            continue
        del pending[key]
        save(path, pending)
    for key, target in desired.items():
        if key in pending:
            continue
        try:
            original = read(key)
            if original == target:
                continue
            pausing = key.startswith("app:")
            pending[key] = [original, None if pausing else target]
            save(path, pending)
            write(key, target)
            if read(key) != target:
                raise OSError("Change not confirmed")
            if pausing:
                pending[key][1] = True
                try:
                    save(path, pending)
                except OSError:
                    write(key, original)
                    raise
        except Exception:
            errors.append(key)
    if not pending:
        path.unlink(missing_ok=True)
    return errors
