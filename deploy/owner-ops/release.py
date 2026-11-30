"""Install and switch content-addressed owner services on a provisioned systemd host."""

import argparse
from contextlib import contextmanager
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import tempfile
import time


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BASE = Path('/opt/fca-owner-ops')
RELEASES = BASE / 'releases'
UNITS = Path('/etc/systemd/system')
OBSERVER = Path('research/demand-2026-11/fare-observer')
ARENA_QUEUE = Path('data/industry-arena')
ARENA_QUEUE_FILES = ('collection-queue.json', 'collection-known.json')
VERSION = re.compile(r'[0-9a-f]{64}')
MANIFEST = 'manifest.json'
ROLES = ('tickets', 'charges', 'discovery', 'ingest')
DAEMONS = ('fca-bot.service', 'fca-admin.service')
TRIGGERS = ('fca-admin-snapshot.timer', 'fca-admin-run.path', 'fca-fo-tickets.timer', 'fca-fo-ingest.timer')
EXTRA = ('fca-fo-charges.timer', 'fca-fo-discovery.timer')
ONESHOTS = ('fca-admin-snapshot.service', 'fca-admin-run.service', 'fca-fo-ingest.service',
            *(f'fca-fo@{role}.service' for role in ROLES if role != 'ingest'))
DRAIN_TIMEOUT = 480


def call(*args):
    subprocess.run(args, check=True)


def systemctl(action, *units):
    if units or action == 'daemon-reload':
        call('systemctl', action, *units)


def active(unit):
    return subprocess.run(['systemctl', 'is-active', '--quiet', unit]).returncode == 0


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(root):
    files = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f'Invalid release entry: {path}')
        name = path.relative_to(root).as_posix()
        if path.is_file() and name != MANIFEST:
            files[name] = digest(path)
    return (json.dumps(files, sort_keys=True, separators=(',', ':')) + '\n').encode()


def verified(version):
    if not VERSION.fullmatch(version):
        raise ValueError(f'Invalid release id: {version}')
    release = RELEASES / version
    if release.is_symlink() or not release.is_dir():
        raise ValueError(f'Release is unavailable: {version}')
    manifest = release / MANIFEST
    if manifest.is_symlink() or digest(manifest) != version or manifest.read_bytes() != inventory(release):
        raise ValueError(f'Release checksum mismatch: {version}')
    return release


@contextmanager
def locked():
    descriptor = os.open(BASE / '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'r+') as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Unexpected owner-ops lock permissions')
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def stage(source, seed):
    with tempfile.TemporaryDirectory(prefix='.stage-', dir=RELEASES) as temporary:
        release = Path(temporary) / 'release'
        for relative in ('flightcostapp', 'data/charges'):
            shutil.copytree(source / relative, release / relative, symlinks=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
        queue = source / ARENA_QUEUE
        if queue.is_symlink():
            raise ValueError(f'Invalid Arena queue directory: {queue}')
        if queue.exists():
            (release / ARENA_QUEUE).mkdir()
            for name in ARENA_QUEUE_FILES:
                path = queue / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f'Invalid Arena queue file: {path}')
                shutil.copyfile(path, release / ARENA_QUEUE / name)
        (release / 'research').mkdir()
        shutil.copyfile(source / 'research/index.yaml', release / 'research/index.yaml')
        observer = release / 'observer'
        observer.mkdir()
        for name in ('observe.py', 'boundary_check.py', 'candidate_source.py', 'evidence.py'):
            shutil.copyfile(source / OBSERVER / name, observer / name)
        shutil.copyfile(source / 'flightcostapp/ticket_controls.py', observer / 'ticket_controls.py')
        shutil.copyfile(seed, observer / 'queue.json.gz')
        manifest = release / MANIFEST
        manifest.write_bytes(inventory(release))
        version = digest(manifest)
        if not (RELEASES / version).exists():
            for path in release.rglob('*'):
                path.chmod(0o755 if path.is_dir() else 0o444)
            release.chmod(0o755)
            release.rename(RELEASES / version)
    verified(version)
    return version


def directory(path, mode, user='root', group='root'):
    path = Path(path)
    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid
    try:
        path.mkdir(mode=mode)
    except FileExistsError:
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != gid
                or stat.S_IMODE(info.st_mode) != mode):
            raise ValueError(f'Unexpected directory ownership or mode: {path}')
    else:
        os.chown(path, uid, gid)
        path.chmod(mode)


def provision_state():
    try:
        grp.getgrnam('fca-fo-handoff')
    except KeyError:
        call('groupadd', '--system', 'fca-fo-handoff')
    for role in ROLES:
        user = f'fca-fo-{role}'
        try:
            pwd.getpwnam(user)
        except KeyError:
            call('useradd', '--system', '--user-group', '--no-create-home', '--shell', '/usr/sbin/nologin', user)
    directory('/var/lib/fca-admin-snapshot', 0o750, 'root', 'fcabot')
    directory('/srv/fca/agent/queue/airport-admin', 0o2770, 'agent', 'fcaq')
    directory('/var/spool/fca-fare-observer', 0o755)
    for role in ROLES:
        user = f'fca-fo-{role}'
        directory(f'/var/lib/{user}', 0o700, user, user)
        if role != 'ingest':
            directory(f'/var/spool/fca-fare-observer/{role}', 0o2750, user, 'fca-fo-handoff')
    directory('/var/spool/fca-fare-observer/ticket-admin', 0o2750, 'fcabot', 'fca-fo-tickets')


def configs():
    units = {UNITS / path.name: path.read_bytes() for path in HERE.glob('fca-*') if path.is_file()}
    units[UNITS / 'fca-bot.service'] = (REPO / 'deploy/fca-bot.service').read_bytes()
    units[UNITS / 'fca-bot.service.d/95-owner-ops.conf'] = (
        b'[Service]\nExecStart=\nExecStart=/opt/fca-owner-ops/run.sh bot\n'
    )
    for path in sorted((REPO / OBSERVER / 'units').iterdir()):
        target = UNITS / path.name
        if path.suffix == '.conf':
            target = UNITS / f'fca-fo@{path.stem}.service.d/observer.conf'
        data = path.read_bytes()
        for filename, role in ((b'boundary_check.py', b'boundary'), (b'observe.py', b'observer')):
            data = data.replace(b'/usr/bin/python3 -B /opt/fca-fare-observer/' + filename,
                                b'/opt/fca-owner-ops/run.sh ' + role)
        units[target] = data
    return units


def write_config(files, mode):
    for path, data in files.items():
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.read_bytes() != data)):
            raise ValueError(f'Existing installation differs: {path}')
    for path, data in files.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream:
                stream.write(data)
            path.chmod(mode)


def selected(name):
    path = BASE / name
    if not path.is_symlink():
        if path.exists():
            raise ValueError(f'Invalid release pointer: {path}')
        return None
    target = os.readlink(path)
    if not target.startswith('releases/') or not VERSION.fullmatch(target[9:]):
        raise ValueError(f'Invalid release pointer: {path}')
    return target[9:]


def select(name, version):
    path = BASE / name
    temporary = BASE / ('.' + name + '.next')
    temporary.unlink(missing_ok=True)
    temporary.symlink_to('releases/' + version)
    temporary.replace(path)


def wait_idle(timeout=40):
    deadline = time.monotonic() + timeout
    while True:
        states = subprocess.check_output(['systemctl', 'show', '-p', 'ActiveState', '--value', *ONESHOTS], text=True)
        if not {'active', 'activating', 'deactivating', 'reloading'} & set(states.split()):
            return
        if time.monotonic() >= deadline:
            raise ValueError('An owner-ops job is still running')
        time.sleep(0.25)


def start(daemons, triggers):
    systemctl('start', *daemons)
    systemctl('start', *triggers)
    for unit in (*daemons, *triggers):
        if not active(unit):
            raise ValueError(f'Service did not start: {unit}')


def activate(version, *, expected_current=None):
    verified(version)
    current = selected('current')
    if expected_current is not None and current != expected_current:
        raise ValueError('The active owner-ops release differs from the expected release')
    if current is None:
        raise ValueError('Install the owner services first')
    if version == current:
        return
    verified(current)
    triggers = tuple(unit for unit in (*TRIGGERS, *EXTRA) if active(unit))
    daemons = tuple(unit for unit in DAEMONS if active(unit))
    try:
        systemctl('stop', *triggers)
        wait_idle(DRAIN_TIMEOUT)
        systemctl('stop', *daemons)
        select('current', version)
    except (OSError, ValueError, subprocess.CalledProcessError):
        start(daemons, triggers)
        raise
    try:
        start(daemons, triggers)
        select('previous', current)
    except (OSError, ValueError, subprocess.CalledProcessError):
        systemctl('stop', *triggers)
        wait_idle(DRAIN_TIMEOUT)
        systemctl('stop', *daemons)
        select('current', current)
        start(daemons, triggers)
        raise


def install(version):
    verified(version)
    current = selected('current')
    if current and current != version:
        raise ValueError('Use activate to switch the installed services')
    if not Path('/srv/fca/venv/bin/python').is_file():
        raise ValueError('The base FlightCost service environment is missing')
    if not all(Path(path).is_file() for path in ('/etc/fca/bot.env', '/etc/fca/bot.token',
                                                '/etc/fca-fare-observer/ticket-token')):
        raise ValueError('The bot and observer credentials must be provisioned first')
    call('/usr/bin/python3', '-c', 'import yaml')
    provision_state()
    write_config({BASE / 'run.sh': (HERE / 'run.sh').read_bytes()}, 0o555)
    write_config(configs(), 0o644)
    call('systemctl', 'daemon-reload')
    if current is not None:
        systemctl('enable', *DAEMONS, *TRIGGERS)
        start(DAEMONS, TRIGGERS)
        return
    units = (*DAEMONS, *TRIGGERS)
    added = [unit for unit in units if subprocess.run(
        ['systemctl', 'is-enabled', '--quiet', unit]).returncode != 0]
    select('current', version)
    try:
        systemctl('enable', *units)
        start(DAEMONS, TRIGGERS)
    except (OSError, ValueError, subprocess.CalledProcessError):
        systemctl('stop', *TRIGGERS)
        wait_idle()
        systemctl('stop', *DAEMONS)
        systemctl('disable', *added)
        (BASE / 'current').unlink()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('stage')
    build.add_argument('source', type=Path)
    build.add_argument('seed', type=Path)
    commands.add_parser('install').add_argument('version')
    activation = commands.add_parser('activate')
    activation.add_argument('version')
    activation.add_argument('--expected-current')
    commands.add_parser('rollback')
    args = parser.parse_args()
    if os.geteuid() != 0 or not Path('/run/systemd/system').is_dir():
        parser.error('Run as root on a systemd host')
    try:
        directory(BASE, 0o755)
        directory(RELEASES, 0o755)
        with locked():
            if args.command == 'stage':
                print(stage(args.source, args.seed))
                return
            if args.command == 'install':
                install(args.version)
            elif args.command == 'activate':
                if args.expected_current is not None and not VERSION.fullmatch(args.expected_current):
                    raise ValueError('Invalid expected active owner-ops release')
                activate(args.version, expected_current=args.expected_current)
            else:
                version = selected('previous')
                if not version:
                    raise ValueError('There is no previous release')
                activate(version)
            print(selected('current'))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
