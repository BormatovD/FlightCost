"""Arm a single reviewed owner-ops release for the GitHub deployment."""

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
from urllib.request import ProxyHandler, build_opener

import agent_entrypoint
import release

sys.path.insert(0, str(release.REPO))
from flightcostapp.probe import probe_url


HERE = Path(__file__).resolve().parent
APP = Path('/srv/fca/app')
TREE = release.BASE / 'publish-tree'
RESULT = release.BASE / 'publish-result'
RECEIPTS = release.BASE / 'publish-receipts'
READY = APP.parent / 'owner-ops.ready'
UNIT = 'fca-owner-ops-publish'
STATUS_URL = probe_url('http://127.0.0.1:8000/healthz')
GIT_HASH = re.compile('[0-9a-f]{40}')


def definitions(tree, version, expected_current=None, *, sync_agent=False):
    if not re.fullmatch(r'/opt/fca-owner-ops/prepared/[0-9a-f]{40}/deploy/owner-ops', str(HERE)):
        raise ValueError('Install the reviewed checkout in the root-owned preparation directory first')
    if HERE.parent.parent.name != tree:
        raise ValueError('The preparation directory must match the reviewed Git tree')
    expected = f' --expected-current {expected_current}' if expected_current is not None else ''
    agent = ' --sync-agent' if sync_agent else ''
    return {
        release.UNITS / f'{UNIT}.path': (
            f'[Path]\nPathChanged={READY}\nUnit={UNIT}.service\n'
        ).encode(),
        release.UNITS / f'{UNIT}.service': (
            '[Service]\nType=oneshot\n'
            f'ExecStart=/usr/bin/python3 -E -B {HERE / "publish.py"} apply {tree} {version}{expected}{agent}\n'
            'TimeoutStartSec=20min\n'
        ).encode(),
        TREE: (tree + '\n').encode(),
    }


def save_receipt_once(tree, contents):
    try:
        descriptor = os.open(RECEIPTS / tree, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(contents)
    return True


def archive_previous_receipt():
    try:
        info = RESULT.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError('Unexpected ownership, type or permissions of the publication receipt')
    content = RESULT.read_bytes()
    fields = content.decode('ascii').split()
    if (len(fields) != 4 or not all(GIT_HASH.fullmatch(value) for value in fields[:2])
            or not release.VERSION.fullmatch(fields[2]) or fields[3] not in {'applied', 'failed'}):
        raise ValueError('Invalid previous owner-ops publication receipt')
    save_receipt_once(fields[0], content)


def arm(tree, version, expected_current=None, *, sync_agent=False):
    with release.locked():
        release.verified(version)
        if release.selected('current') != expected_current:
            raise ValueError('The active owner-ops release differs from the expected release')
        if expected_current is not None:
            release.verified(expected_current)
        files = definitions(tree, version, expected_current, sync_agent=sync_agent)
        if any(path.exists() or path.is_symlink() for path in files):
            raise ValueError('An owner-ops publication is already prepared')
        release.directory(RECEIPTS, 0o755)
        archive_previous_receipt()
        previous = RECEIPTS / tree
        if previous.exists() or previous.is_symlink():
            raise ValueError('The reviewed Git tree already has an owner-ops publication receipt')
        if sync_agent:
            agent_entrypoint.check_layout()
        try:
            release.write_config(files, 0o644)
            release.systemctl('daemon-reload')
            service = f'{UNIT}.service'
            expected = next(line.removeprefix('ExecStart=') for line in
                            files[release.UNITS / service].decode().splitlines()
                            if line.startswith('ExecStart='))
            loaded = subprocess.check_output(
                ['systemctl', 'show', '--value', '-p', 'ExecStart', service], text=True,
            )
            if re.findall(r'argv\[\]=(.*?)\s+;', loaded) != [expected]:
                raise ValueError('systemd did not load the prepared publication command')
            release.systemctl('start', f'{UNIT}.path')
        except (OSError, ValueError, subprocess.CalledProcessError):
            for path in files:
                path.unlink(missing_ok=True)
            release.systemctl('daemon-reload')
            raise


def disarm(tree, version, expected_current=None, *, sync_agent=False):
    with release.locked():
        files = definitions(tree, version, expected_current, sync_agent=sync_agent)
        if any(path.is_symlink() or path.read_bytes() != contents for path, contents in files.items()):
            raise ValueError('The prepared unit or Git tree changed')
        release.systemctl('stop', f'{UNIT}.path')
        state = subprocess.check_output(
            ['systemctl', 'show', '--value', '-p', 'ActiveState', f'{UNIT}.service'], text=True,
        ).strip()
        if state not in {'inactive', 'failed'}:
            raise ValueError('The one-time publication is still running')
        for path in files:
            path.unlink()
        release.systemctl('daemon-reload')


def git_revision():
    deploy = pwd.getpwnam('deploy')
    commit, tree = subprocess.check_output(
        ['/usr/bin/git', '-C', APP, 'rev-parse', 'HEAD', 'HEAD^{tree}'],
        user=deploy.pw_uid, group=deploy.pw_gid, extra_groups=(), text=True, timeout=5,
    ).splitlines()
    if not (GIT_HASH.fullmatch(commit) and GIT_HASH.fullmatch(tree)):
        raise ValueError('Invalid site revision')
    return commit, tree


def receipt(tree, commit, version, outcome):
    return f'{tree} {commit} {version} {outcome}\n'.encode('ascii')


def write_result(target, data, mode):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)


def record(tree, commit, version, outcome):
    data = receipt(tree, commit, version, outcome)
    for target in (RECEIPTS / tree, RESULT):
        write_result(target, data, 0o644)


def activate_managed(version, expected_current, *, sync_agent):
    with release.locked():
        if release.selected('current') != expected_current:
            raise ValueError('The active owner-ops release differs from the expected release')
        with agent_entrypoint.use_reviewed_checkout(sync_agent):
            release.activate(version, expected_current=expected_current)


def apply(tree, version, expected_current=None, *, sync_agent=False):
    if TREE.read_text(encoding='ascii').strip() != tree:
        return
    commit, checked_tree = git_revision()
    # Claim the exact tree before any service changes, including when a run is interrupted.
    if checked_tree != tree or not save_receipt_once(tree, receipt(tree, commit, version, 'started')):
        return
    try:
        with build_opener(ProxyHandler({})).open(STATUS_URL, timeout=5) as response:
            status = json.load(response)
        displayed = status.get('version') if isinstance(status, dict) else None
        if not isinstance(displayed, str) or not re.fullmatch('[0-9a-f]{7,40}', displayed) or not commit.startswith(displayed):
            raise ValueError('FlightCost must serve the reviewed revision before switching the owner services')
        if expected_current is None:
            subprocess.run(['/usr/bin/python3', '-E', '-B', HERE / 'migrate.py', 'install', version], check=True)
        else:
            activate_managed(version, expected_current, sync_agent=sync_agent)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        record(tree, commit, version, 'failed')
        with suppress(OSError):
            message = f'{type(error).__name__}: {error}'[:512]
            write_result(RECEIPTS / f'{tree}.error', (message + '\n').encode('utf-8', 'replace'), 0o600)
        raise
    record(tree, commit, version, 'applied')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('arm', 'apply', 'disarm'))
    parser.add_argument('tree')
    parser.add_argument('version')
    parser.add_argument('--expected-current')
    parser.add_argument('--sync-agent', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0 or not Path('/run/systemd/system').is_dir():
        parser.error('Run as root on a systemd host')
    if not GIT_HASH.fullmatch(args.tree) or not release.VERSION.fullmatch(args.version):
        parser.error('A reviewed Git tree and staged owner-ops version are required')
    if args.expected_current is not None and not release.VERSION.fullmatch(args.expected_current):
        parser.error('Invalid expected active owner-ops release')
    if args.sync_agent and args.expected_current is None:
        parser.error('Agent synchronization requires the exact active owner-ops release')
    try:
        release.directory(release.BASE, 0o755)
        {'arm': arm, 'apply': apply, 'disarm': disarm}[args.action](
            args.tree, args.version, args.expected_current, sync_agent=args.sync_agent,
        )
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
