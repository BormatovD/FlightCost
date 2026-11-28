"""Move an existing owner-ops installation to a staged release without replacing its units."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

import release


DROP_IN = 'zz-owner-ops.conf'
COMMANDS = ('ExecStartPre', 'ExecStart')
TRIGGERS = (*release.TRIGGERS, *release.EXTRA)
ERRORS = (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt)


def command_lines(data, property_name):
    prefix = property_name.encode() + b'='
    return [line[len(prefix):] for line in data.splitlines()
            if line.startswith(prefix) and line != prefix]


def plan():
    configs = release.configs()
    root = release.UNITS
    sources = {
        'fca-bot.service': ('fca-bot.service.d/95-owner-ops.conf',),
        'fca-admin.service': ('fca-admin.service',),
        'fca-admin-snapshot.service': ('fca-admin-snapshot.service',),
        'fca-fo-ingest.service': ('fca-fo-ingest.service',),
    }
    for role in release.ROLES:
        if role != 'ingest':
            unit = f'fca-fo@{role}.service'
            sources[unit] = ('fca-fo@.service',)
            if root / f'{unit}.d/observer.conf' in configs:
                sources[unit] += (f'{unit}.d/observer.conf',)

    definitions = {}
    for unit, paths in sources.items():
        commands = {}
        for property_name in COMMANDS:
            for path in reversed(paths):
                values = command_lines(configs[root / path], property_name)
                if values:
                    commands[property_name] = values
                    break
        if 'ExecStart' not in commands or any(
            not value.startswith(os.fsencode(release.BASE / 'run.sh') + b' ')
            for values in commands.values() for value in values
        ):
            raise ValueError(f'Unmanaged launch command in release for {unit}')
        definitions[unit] = commands
    return definitions


def drop_in(unit):
    return release.UNITS / f'{unit}.d' / DROP_IN


def override(commands):
    contents = [b'[Service]']
    for key, values in commands.items():
        name = key.encode() + b'='
        contents.append(name)
        contents.extend(name + value for value in values)
    return b'\n'.join(contents) + b'\n'


def safe_path(path, kind, *, missing=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing:
            return False
        raise
    if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f'Unexpected ownership, type or permissions: {path}')
    return True


def show(unit, property_name):
    return subprocess.check_output(
        ['systemctl', 'show', '--value', '-p', property_name, '--', unit],
        text=True,
    ).strip()


def check_layout(definitions, *, managed):
    launcher = release.BASE / 'run.sh'
    if not managed and safe_path(launcher, stat.S_ISREG, missing=True) and (
        launcher.read_bytes() != (release.HERE / 'run.sh').read_bytes()
        or not launcher.stat().st_mode & stat.S_IXOTH
    ):
        raise ValueError(f'Existing launcher differs: {launcher}')
    for unit, commands in definitions.items():
        path = drop_in(unit)
        safe_path(path.parent, stat.S_ISDIR, missing=True)
        if show(unit, 'LoadState') != 'loaded' or show(unit, 'NeedDaemonReload') == 'yes':
            raise ValueError(f'Unit is missing, masked or has unapplied changes: {unit}')
        if safe_path(path, stat.S_ISREG, missing=not managed):
            if not managed or path.read_bytes() != override(commands):
                raise ValueError(f'Existing drop-in differs or is already managed: {path}')
        for loaded in map(Path, show(unit, 'DropInPaths').split()):
            if loaded == path and managed:
                continue
            if loaded.name in {DROP_IN, '95-owner-ops.conf'}:
                raise ValueError(f'Conflicting owner-ops drop-in: {loaded}')
            if loaded.name > DROP_IN and any(
                re.search(rb'^\s*' + key.encode() + rb'\s*=', loaded.read_bytes(), re.MULTILINE)
                for key in commands
            ):
                raise ValueError(f'Later drop-in changes the launch command: {loaded}')


def verify_loaded(definitions, *, managed):
    for unit, commands in definitions.items():
        installed = str(drop_in(unit)) in show(unit, 'DropInPaths').split()
        if installed != managed:
            raise ValueError(f'Unexpected managed drop-in state for {unit}')
        role = unit.split('@', 1)[-1].removesuffix('.service')
        for key, values in commands.items():
            loaded = show(unit, key)
            if managed:
                actual = re.findall(r'argv\[\]=(.*?)\s+;', loaded)
                expected = [os.fsdecode(value).replace('%i', role) for value in values]
                if actual != expected:
                    raise ValueError(f'Unexpected loaded {key} for {unit}')
            elif str(release.BASE / 'run.sh') in loaded:
                raise ValueError(f'Managed launcher still in {key} for {unit}')


def create_file(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.owner-ops-') as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.link(stream.name, path)


def restore_activity(daemons, triggers):
    release.start(daemons, ())
    if daemons:
        identities = {unit: (show(unit, 'MainPID'), show(unit, 'InvocationID')) for unit in daemons}
        time.sleep(2)
        for unit, (pid, invocation) in identities.items():
            if (not pid.isdecimal() or int(pid) == 0 or not re.fullmatch(r'[0-9a-f]{32}', invocation)
                    or invocation == '0' * 32 or show(unit, 'MainPID') != pid
                    or show(unit, 'InvocationID') != invocation or not release.active(unit)):
                raise ValueError(f'Daemon did not stay up: {unit}')
    release.start((), triggers)


def running(units):
    states = {unit: show(unit, 'ActiveState') for unit in units}
    for unit, state in states.items():
        if state not in {'active', 'inactive', 'failed'}:
            raise ValueError(f'Unit is still changing state: {unit} ({state})')
    return tuple(unit for unit, state in states.items() if state == 'active')


def check(version, *, installing):
    current = release.selected('current')
    previous = release.selected('previous')
    if previous is not None or current != (None if installing else version):
        raise ValueError('Expected a legacy installation or the exact one-time migrated release')
    if installing:
        release.verified(version)
    definitions = plan()
    check_layout(definitions, managed=not installing)
    verify_loaded(definitions, managed=not installing)
    return definitions


def migrate(version, *, installing):
    definitions = check(version, installing=installing)
    triggers = running(TRIGGERS)
    daemons = running(release.DAEMONS)
    launcher = release.BASE / 'run.sh'
    files_changed = []
    created_dirs = []
    pointer_changed = False
    try:
        release.systemctl('stop', *triggers)
        release.wait_idle(480)
        release.systemctl('stop', *daemons)
        if installing:
            if not launcher.exists():
                create_file(launcher, (release.HERE / 'run.sh').read_bytes(), 0o555)
                files_changed.append((launcher, None))
            for unit, commands in definitions.items():
                path = drop_in(unit)
                if not path.parent.exists():
                    path.parent.mkdir(mode=0o755)
                    created_dirs.append(path.parent)
                create_file(path, override(commands), 0o644)
                files_changed.append((path, None))
            release.select('current', version)
        else:
            for unit, commands in definitions.items():
                path = drop_in(unit)
                path.unlink()
                files_changed.append((path, override(commands)))
            (release.BASE / 'current').unlink()
        pointer_changed = True
        release.call('systemctl', 'daemon-reload')
        verify_loaded(definitions, managed=installing)
        restore_activity(daemons, triggers)
    except ERRORS as error:
        try:
            if files_changed or created_dirs or pointer_changed:
                release.systemctl('stop', *triggers)
                release.wait_idle(480)
                release.systemctl('stop', *daemons)
                for path, old in reversed(files_changed):
                    if old is None:
                        path.unlink()
                    else:
                        create_file(path, old, 0o644)
                for directory in reversed(created_dirs):
                    directory.rmdir()
                if pointer_changed:
                    if installing:
                        (release.BASE / 'current').unlink()
                    else:
                        release.select('current', version)
                release.call('systemctl', 'daemon-reload')
                verify_loaded(definitions, managed=not installing)
            restore_activity(daemons, triggers)
        except ERRORS as recovery:
            raise ValueError(f'Migration failed ({error}); recovery also failed ({recovery})') from recovery
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'install', 'rollback'))
    parser.add_argument('version')
    args = parser.parse_args()
    if os.geteuid() != 0 or not Path('/run/systemd/system').is_dir():
        parser.error('Run as root on a systemd host')
    if not release.VERSION.fullmatch(args.version):
        parser.error('Expected a 64-character release identifier')
    try:
        safe_path(release.BASE, stat.S_ISDIR)
        safe_path(release.RELEASES, stat.S_ISDIR)
        safe_path(release.UNITS, stat.S_ISDIR)
        lock = release.BASE / '.lock'
        safe_path(lock, stat.S_ISREG)
        with lock.open('r+') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            if args.action == 'check':
                check(args.version, installing=True)
            else:
                migrate(args.version, installing=args.action == 'install')
    except ERRORS as error:
        parser.error(str(error) or type(error).__name__)
    print(f'{args.action} {args.version}')


if __name__ == '__main__':
    main()
