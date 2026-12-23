#!/bin/sh
# Install only from verified root-private staging. Removal uses the installed copy.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 022
[ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || exit 1
case "${SUDO_UID:-}" in ''|0|*[!0-9]*) exit 1;; esac
label=io.wakivo.power
base=/Library/PrivilegedHelperTools/$label
plist=/Library/LaunchDaemons/$label.plist
domain=system/$label

registered() {
    launchctl print "$domain" >/dev/null 2>&1
}

# Compare against an absent service on this OS. A failed launchctl invocation
# alone cannot distinguish "absent" from loss of access to the system domain.
absent() {
    launchctl print system >/dev/null 2>&1 || return 1
    launchctl print "system/$label.absent.$$" >/dev/null 2>&1 && return 1
    missing=$?
    registered && return 1
    [ "$?" = "$missing" ]
}

cleanup() {
    [ ! -e "$base/pending.json" ] || return 1
    if registered; then
        launchctl bootout "$domain" || return 1
    fi
    absent || return 1
    if [ -e "$base/pending.json" ]; then
        launchctl bootstrap system "$plist" || return 1
        return 1
    fi
    if [ -e "$plist" ]; then
        cmp -s "$plist" "$base/job.plist" || return 1
        rm "$plist" || return 1
    fi
    rm -f "$base/client" "$base/helper" "$base/recover" "$base/job.plist" "$base/lock" "$base/remove.sh" || return 1
    rmdir "$base" || return 1
    [ ! -e "$base" ] && [ ! -e "$plist" ]
}

rollback() {
    trap - EXIT
    if ! cleanup; then
        echo 'Cleanup incomplete. Keep the recovery files and inspect the system job.' >&2
    fi
    exit 1
}

case "${1:-}" in
    install)
        cd "$(dirname "$0")"
        [ "$(stat -f '%u:%Lp' .)" = 0:700 ] || exit 1
        if [ -e "$base" ] || [ -L "$base" ] || [ -e "$plist" ] || [ -L "$plist" ] || ! absent; then
            echo 'Existing or uncertain installation. Inspect before reinstalling.' >&2
            exit 1
        fi
        mkdir -p /Library/PrivilegedHelperTools
        mkdir -m 755 "$base"
        trap rollback EXIT
        trap 'exit 1' HUP INT TERM
        for name in client helper recover; do
            [ -f "$name" ] && [ ! -L "$name" ] || exit 1
            install -o root -g wheel -m 755 "$name" "$base/$name"
            codesign --verify --strict -R="identifier \"$label.$name\"" "$base/$name"
        done
        chmod 500 "$base/recover"
        install -o root -g wheel -m 500 install.sh "$base/remove.sh"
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
        launchctl bootstrap system "$plist"
        registered
        cd /
        /usr/bin/sudo -n -u "#$SUDO_UID" "$base/client" status
        trap - EXIT HUP INT TERM
        ;;
    remove)
        [ -d "$base" ] && [ ! -L "$base" ] && [ -f "$plist" ] || exit 1
        cmp -s "$plist" "$base/job.plist" || exit 1
        cleanup || { echo 'Removal blocked. Check recovery and registration.' >&2; exit 1; }
        ;;
    *) echo 'Expected install or remove.' >&2; exit 1;;
esac
