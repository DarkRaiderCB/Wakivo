# Trusted bootstrap. Review this text independently of the kit and pass it
# by value to /bin/sh -c. $1 is the kit directory, $2 the retained approval.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 077
[ "$(id -u)" = 0 ] && [ "$(uname -s)" = Darwin ] || exit 1
case "$2" in ''|*[!a-f0-9]*) exit 1;; esac
[ "${#2}" = 64 ] || exit 1
cd "$1"
stage=$(mktemp -d /private/var/root/wakivo.XXXXXXXX)
trap 'rm -f "$stage/client" "$stage/helper" "$stage/recover" "$stage/install.sh"; rmdir "$stage"' EXIT
for name in client helper recover install.sh; do
    [ -f "$name" ] && [ ! -L "$name" ] || exit 1
    /usr/bin/install -o root -g wheel -m 500 "$name" "$stage/$name"
done
cd "$stage"
manifest=$(shasum -a 256 client helper recover install.sh)
digest=$(printf '%s\n' "$manifest" | shasum -a 256)
if [ "${digest%% *}" != "$2" ]; then
    echo 'Staged files differ from the approved kit.' >&2
    exit 1
fi
/bin/sh ./install.sh install
