#!/bin/sh
# Review this script and the two native binaries before an administrator runs it.
# Never execute the package's Python interpreter as root.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 022
[ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || exit 1
case "${SUDO_UID:-}" in ''|0|*[!0-9]*) exit 1;; esac
label=io.wakivo.power
base=/Library/PrivilegedHelperTools/$label
plist=/Library/LaunchDaemons/$label.plist
case "${1:-}" in
    install)
        if [ -e "$base" ] || [ -L "$base" ] || [ -e "$plist" ] || [ -L "$plist" ]; then
            echo 'Existing installation detected. Restore and remove it first.' >&2
            exit 1
        fi
        cd "$(dirname "$0")"
        mkdir -p /Library/PrivilegedHelperTools
        mkdir -m 755 "$base"
        trap 'rm -f "$base/client" "$base/helper" "$base/job.plist"; rmdir "$base"' EXIT
        for name in client helper; do
            [ -f "$name" ] && [ ! -L "$name" ] || exit 1
            install -o root -g wheel -m 755 "$name" "$base/$name"
            codesign --verify --strict -R="identifier \"$label.$name\"" "$base/$name"
        done
        cat > "$base/job.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>Label</key><string>$label</string>
<key>ProgramArguments</key><array><string>$base/helper</string><string>$SUDO_UID</string></array>
<key>MachServices</key><dict><key>$label</key><true/></dict>
<key>KeepAlive</key><true/>
<key>ThrottleInterval</key><integer>5</integer>
</dict></plist>
EOF
        plutil -lint "$base/job.plist"
        install -o root -g wheel -m 644 "$base/job.plist" "$plist"
        trap - EXIT
        if ! launchctl bootstrap system "$plist"; then
            echo 'Registration failed. Inspect the job before removing it.' >&2
            exit 1
        fi
        ;;
    remove)
        [ -d "$base" ] && [ ! -L "$base" ] && [ -f "$plist" ] || exit 1
        cmp -s "$plist" "$base/job.plist" || exit 1
        if [ -e "$base/pending.json" ]; then
            echo 'Power settings pending. Keep the helper installed.' >&2
            exit 1
        fi
        if launchctl print "system/$label" >/dev/null 2>&1; then
            launchctl bootout "system/$label"
        fi
        if [ -e "$base/pending.json" ]; then
            launchctl bootstrap system "$plist"
            exit 1
        fi
        rm -f "$plist" "$base/job.plist" "$base/client" "$base/helper" "$base/lock"
        rmdir "$base"
        ;;
    *) echo 'Expected install or remove.' >&2; exit 1;;
esac
