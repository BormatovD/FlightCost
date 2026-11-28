"""Arm a single reviewed owner-ops release for the GitHub deployment."""

import argparse
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
from urllib.request import ProxyHandler, build_opener

import release

sys.path.insert(0, str(release.REPO))
from flightcostapp.probe import probe_url


HERE = Path(__file__).resolve().parent
APP = Path('/srv/fca/app')
TREE = release.BASE / 'publish-tree'
RESULT = release.BASE / 'publish-result'
READY = APP.parent / 'owner-ops.ready'
UNIT = 'fca-owner-ops-publish'
STATUS_URL = probe_url('http://127.0.0.1:8000/healthz')
GIT_HASH = re.compile('[0-9a-f]{40}')


def definitions(tree, version):
    if not re.fullmatch(r'/opt/fca-owner-ops/prepared/[0-9a-f]{40}/deploy/owner-ops', str(HERE)):
        raise ValueError('Install the reviewed checkout in the root-owned preparation directory first')
    if HERE.parent.parent.name != tree:
        raise ValueError('The preparation directory must match the reviewed Git tree')
    return {
        release.UNITS / f'{UNIT}.path': (
            f'[Path]\nPathChanged={READY}\nUnit={UNIT}.service\n'
        ).encode(),
        release.UNITS / f'{UNIT}.service': (
            '[Service]\nType=oneshot\n'
            f'ExecStart=/usr/bin/python3 -E -B {HERE / "publish.py"} apply {tree} {version}\n'
            'TimeoutStartSec=20min\n'
        ).encode(),
        TREE: (tree + '\n').encode(),
    }


def arm(tree, version):
    release.verified(version)
    if release.selected('current') is not None:
        raise ValueError('The current installation is already managed')
    files = definitions(tree, version)
    if any(path.exists() or path.is_symlink() for path in (*files, RESULT)):
        raise ValueError('An owner-ops publication is already prepared')
    try:
        release.write_config(files, 0o644)
        release.systemctl('daemon-reload')
        release.systemctl('start', f'{UNIT}.path')
    except (OSError, ValueError, subprocess.CalledProcessError):
        for path in files:
            path.unlink(missing_ok=True)
        release.systemctl('daemon-reload')
        raise


def disarm(tree, version):
    files = definitions(tree, version)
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


def record(tree, commit, version, outcome):
    pending = RESULT.with_suffix('.next')
    pending.write_text(f'{tree} {commit} {version} {outcome}\n', encoding='ascii')
    pending.chmod(0o644)
    pending.replace(RESULT)


def apply(tree, version):
    if TREE.read_text(encoding='ascii').strip() != tree or RESULT.exists():
        return
    commit, checked_tree = git_revision()
    if checked_tree != tree:
        return
    try:
        with build_opener(ProxyHandler({})).open(STATUS_URL, timeout=5) as response:
            displayed = json.load(response)['version']
        if not isinstance(displayed, str) or not re.fullmatch('[0-9a-f]{7,40}', displayed) or not commit.startswith(displayed):
            raise ValueError('FlightCost must serve the reviewed revision before switching the owner services')
        subprocess.run(['/usr/bin/python3', '-E', '-B', HERE / 'migrate.py', 'install', version], check=True)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        record(tree, commit, version, 'failed')
        raise
    record(tree, commit, version, 'applied')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('arm', 'apply', 'disarm'))
    parser.add_argument('tree')
    parser.add_argument('version')
    args = parser.parse_args()
    if os.geteuid() != 0 or not Path('/run/systemd/system').is_dir():
        parser.error('Run as root on a systemd host')
    if not GIT_HASH.fullmatch(args.tree) or not release.VERSION.fullmatch(args.version):
        parser.error('A reviewed Git tree and staged owner-ops version are required')
    try:
        {'arm': arm, 'apply': apply, 'disarm': disarm}[args.action](args.tree, args.version)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
