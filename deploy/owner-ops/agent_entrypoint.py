"""Route the existing agent services to the checkout released by GitHub."""

from contextlib import contextmanager
from pathlib import Path
import pwd
import re
import stat
import subprocess

import migrate
import release


PYTHON = '/srv/fca/venv/bin/python'
CHECKOUT = Path('/srv/fca/app')
JOBS = ('charges', 'submissions', 'watch', 'fuel', 'night', 'prices', 'reports', 'smoke', 'check')
MODULE = 'flightcostapp.agent_run'
DROP_IN = 'zz-owner-ops-entrypoint.conf'


def check_layout():
    missing = {}
    for job in JOBS:
        unit = f'fca-agent@{job}.service'
        path = release.UNITS / f'{unit}.d' / DROP_IN
        intended = f'{PYTHON} -I -u -m {MODULE} {job}'
        config = f'[Service]\nExecStart=\nExecStart={intended}\n'.encode()
        migrate.safe_path(path.parent, stat.S_ISDIR, missing=True)
        installed = migrate.safe_path(path, stat.S_ISREG, missing=True)
        if installed and path.read_bytes() != config:
            raise ValueError(f'Existing agent entrypoint differs: {path}')
        if migrate.show(unit, 'LoadState') != 'loaded' or migrate.show(unit, 'NeedDaemonReload') == 'yes':
            raise ValueError(f'Agent unit is missing or has unapplied changes: {unit}')
        commands = re.findall(r'argv\[\]=(.*?)\s+;', migrate.show(unit, 'ExecStart'))
        expected = intended if installed else f'{PYTHON} -m {MODULE} {job}'
        if commands != [expected]:
            raise ValueError(f'Unexpected agent start command: {unit}')
        if not installed:
            missing[path] = config
    return missing


def verify_checkout():
    account = pwd.getpwnam('agent')
    lookup = (
        'from importlib.util import find_spec; '
        'print(find_spec("flightcostapp.agent_run").origin); '
        'print(find_spec("flightcostapp.agent_budget").origin)'
    )
    try:
        actual = subprocess.check_output(
            [PYTHON, '-I', '-B', '-c', lookup], text=True, timeout=8,
            cwd='/srv/fca/agent', user=account.pw_uid, group=account.pw_gid, extra_groups=(),
        ).splitlines()
    except subprocess.TimeoutExpired as error:
        raise ValueError('The agent could not resolve the deployed checkout') from error
    package = CHECKOUT / 'flightcostapp'
    if actual != [str(package / 'agent_run.py'), str(package / 'agent_budget.py')]:
        raise ValueError('The isolated agent interpreter must import the deployed checkout')


@contextmanager
def use_reviewed_checkout(enabled):
    if not enabled:
        yield
        return
    missing = check_layout()
    verify_checkout()
    if not missing:
        yield
        return
    files = []
    directories = []
    try:
        for path, config in missing.items():
            if not path.parent.exists():
                path.parent.mkdir(mode=0o755)
                directories.append(path.parent)
            migrate.create_file(path, config, 0o644)
            files.append(path)
        release.systemctl('daemon-reload')
        check_layout()
        yield
    except BaseException:
        for path in reversed(files):
            path.unlink()
        for directory in reversed(directories):
            directory.rmdir()
        if files:
            release.systemctl('daemon-reload')
            check_layout()
        raise
