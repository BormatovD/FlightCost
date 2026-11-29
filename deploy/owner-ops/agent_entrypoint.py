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
DROP_IN = release.UNITS / 'fca-agent@.service.d/zz-owner-ops-entrypoint.conf'
CONFIG = f'[Service]\nExecStart=\nExecStart={PYTHON} -I -u -m {MODULE} %i\n'.encode()


def check_layout():
    migrate.safe_path(DROP_IN.parent, stat.S_ISDIR, missing=True)
    installed = migrate.safe_path(DROP_IN, stat.S_ISREG, missing=True)
    if installed and DROP_IN.read_bytes() != CONFIG:
        raise ValueError(f'Existing agent entrypoint differs: {DROP_IN}')
    options = '-I -u ' if installed else ''
    for job in JOBS:
        unit = f'fca-agent@{job}.service'
        if migrate.show(unit, 'LoadState') != 'loaded' or migrate.show(unit, 'NeedDaemonReload') == 'yes':
            raise ValueError(f'Agent unit is missing or has unapplied changes: {unit}')
        commands = re.findall(r'argv\[\]=(.*?)\s+;', migrate.show(unit, 'ExecStart'))
        if commands != [f'{PYTHON} {options}-m {MODULE} {job}']:
            raise ValueError(f'Unexpected agent start command: {unit}')
    return installed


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
    installed = check_layout()
    verify_checkout()
    if installed:
        yield
        return
    created_directory = not DROP_IN.parent.exists()
    DROP_IN.parent.mkdir(mode=0o755, exist_ok=True)
    created = False
    try:
        migrate.create_file(DROP_IN, CONFIG, 0o644)
        created = True
        release.systemctl('daemon-reload')
        check_layout()
        yield
    except BaseException:
        if created:
            DROP_IN.unlink()
        if created_directory:
            DROP_IN.parent.rmdir()
        if created:
            release.systemctl('daemon-reload')
            check_layout()
        raise
