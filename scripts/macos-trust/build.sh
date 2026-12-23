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
    /usr/bin/clang -Wall -Werror -O2 -fobjc-arc -fblocks -framework AppKit \
        -framework Security -framework IOKit "$@" "$src/$name.m" -o "$out/$name"
    /usr/bin/codesign -fs - --options runtime --identifier "io.wakivo.power.$name" "$out/$name"
    /usr/bin/codesign --verify --strict "$out/$name"
}
case "${2:-}" in
    other) build client -DWAKIVO_TEST -DDIFFERENT_BUILD;;
    ci)
        build helper -DWAKIVO_TEST
        build client -DWAKIVO_TEST
        ;;
    '') build helper; build client;;
    *) exit 2;;
esac
