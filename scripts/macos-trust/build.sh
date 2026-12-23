#!/bin/sh
# Build both binaries as an ordinary user, outside the installation directory.
set -eu
[ "$(id -u)" != 0 ] || exit 1
src=${WAKIVO_NATIVE_SRC:-src/wakivo/native}
out=$1
mkdir -p "$out"
build() {
    name=$1
    shift
    source="$src/$name.m"
    if [ "$name" = client ] && [ "${variant:-}" = ci ]; then
        source="scripts/macos-trust/protocol.m"
    fi
    /usr/bin/clang -Wall -Werror -O2 -fobjc-arc -fblocks -framework AppKit \
        -framework Security -framework IOKit -framework CoreGraphics -I "$src" "$@" "$source" -o "$out/$name"
    /usr/bin/codesign -fs - --options runtime --identifier "io.wakivo.power.$name" "$out/$name"
    /usr/bin/codesign --verify --strict "$out/$name"
}
variant=${2:-}
case "$variant" in
    other) build client -DWAKIVO_TEST -DDIFFERENT_BUILD;;
    live) build helper -DWAKIVO_LIVE_CI; build client -DWAKIVO_TEST;;
    timer) build recover -DWAKIVO_LIVE_CI -DWAKIVO_TIMER_CI; build helper -DWAKIVO_LIVE_CI -DWAKIVO_TIMER_CI; build client -DWAKIVO_TEST;;
    ci)
        build helper -DWAKIVO_TEST
        build client -DWAKIVO_TEST
        ;;
    '') build helper; build client;;
    *) exit 2;;
esac
