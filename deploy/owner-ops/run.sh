#!/bin/sh
set -eu

base=/opt/fca-owner-ops
release=$(readlink -f "$base/current")
version=${release##*/}
case "$release" in
    "$base/releases/"*) ;;
    *) exit 1 ;;
esac
case "$version" in ''|*[!0-9a-f]*) exit 1 ;; esac
[ "${#version}" -eq 64 ] && [ "$release" = "$base/releases/$version" ] || exit 1

role=${1:?supply an owner-ops role}
shift
printf 'owner-ops %s %s\n' "$version" "$role"
export PYTHONPATH="$release"
case "$role" in
    bot) exec /srv/fca/venv/bin/python -B -P -m flightcostapp.bot "$@" ;;
    admin) exec /srv/fca/venv/bin/python -B -P -m flightcostapp.admin_app "$@" ;;
    snapshot) exec /usr/bin/python3 -B -P -m flightcostapp.admin_status "$@" ;;
    observer|boundary)
        export PYTHONPATH="$release/observer"
        if [ "$role" = observer ]; then module=observe.py; else module=boundary_check.py; fi
        exec /usr/bin/python3 -B -P "$release/observer/$module" "$@"
        ;;
    *) exit 2 ;;
esac
