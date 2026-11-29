"""Файлы выкладки согласованы между собой.

Ловит поломку, которая на сервере выглядит тишиной: юнит лежит в
репозитории, но bootstrap.sh его не ставит — таймер копий или забора
просто не существует, и никто об этом не узнаёт, пока не понадобится
копия или пропущенные сутки.
"""

from __future__ import annotations

import pathlib
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

DEPLOY = pathlib.Path(__file__).resolve().parents[1] / "deploy"

with patch.object(sys, "path", [str(DEPLOY / "owner-ops"), *sys.path]):
    import agent_entrypoint


class Deploy(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.boot = (DEPLOY / "bootstrap.sh").read_text(encoding="utf-8")

    def test_every_unit_is_installed(self):
        for unit in sorted(DEPLOY.glob("*.service")) + sorted(DEPLOY.glob("*.timer")):
            self.assertIn(unit.name, self.boot, f"{unit.name} есть, а bootstrap его не ставит")

    def test_every_timer_is_enabled(self):
        for timer in sorted(DEPLOY.glob("*.timer")):
            self.assertRegex(self.boot, rf"systemctl enable[^\n]*{re.escape(timer.name)}",
                             f"{timer.name} ставится, но не включается")

    def test_observer_never_writes_into_published_snapshot(self):
        """`fca publish` подменяет site/data/flightcost.db и вычищает наблюдения."""
        unit = (DEPLOY / "fca-observe.service").read_text(encoding="utf-8")
        exec_line = next(ln for ln in unit.splitlines() if ln.startswith("ExecStart="))
        self.assertIn("--db /srv/fca/observe/", exec_line)
        self.assertNotIn("/srv/fca/site", re.sub(r"(?m)^#.*$", "", unit))

    def test_scripts_referenced_by_units_exist(self):
        for unit in DEPLOY.glob("*.service"):
            for m in re.finditer(r"/srv/fca/app/deploy/([\w.-]+)", unit.read_text(encoding="utf-8")):
                self.assertTrue((DEPLOY / m.group(1)).exists(), f"{unit.name}: нет {m.group(1)}")

    def test_owner_ops_reloads_systemd_without_unit_names(self):
        with patch.object(agent_entrypoint.release, "call") as call:
            agent_entrypoint.release.systemctl("stop")
            agent_entrypoint.release.systemctl("daemon-reload")
        call.assert_called_once_with("systemctl", "daemon-reload")

    def test_swap_root_never_touches_paths_itself(self):
        """Root в swap.sh работает с файлами только через runuser (as_bot/as_dep):
        каталоги out/ и site/data пишут процессы, смотрящие в интернет, и
        любой путь там можно подменить ссылкой на системный файл."""
        body = (DEPLOY / "swap.sh").read_text(encoding="utf-8")
        for ln in body.splitlines():
            code = ln.split("#", 1)[0].strip()
            if not re.search(r'"\$(NEW|TAKE|TMP|SITE|OUT)', code):
                continue
            if code.startswith(("NEW=", "SITE=", "OUT=", "TAKE=", "TMP=$(as_dep", "trap ")):
                continue
            self.assertRegex(code, r"(^|\|\s*)(as_bot|as_dep)\b", f"root трогает путь сам: {code}")


class AgentEntrypoint(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.units = pathlib.Path(directory)
        self.config = self.units / "fca-agent@charges.service.d" / agent_entrypoint.DROP_IN
        self.enterContext(patch.object(agent_entrypoint.release, "UNITS", self.units))
        self.enterContext(patch.object(agent_entrypoint.migrate, "safe_path",
                                       side_effect=lambda path, *_args, **_kwargs: path.exists()))
        self.show = self.enterContext(patch.object(agent_entrypoint.migrate, "show", side_effect=self.property))
        self.reload = self.enterContext(patch.object(agent_entrypoint.release, "systemctl"))
        self.verify = self.enterContext(patch.object(agent_entrypoint, "verify_checkout"))

    def property(self, unit, name):
        if name != "ExecStart":
            return {"LoadState": "loaded", "NeedDaemonReload": "no"}[name]
        job = unit.removeprefix("fca-agent@").removesuffix(".service")
        path = self.units / f"{unit}.d" / agent_entrypoint.DROP_IN
        options = "-I -u " if path.exists() else ""
        return f"{{ argv[]=/srv/fca/venv/bin/python {options}-m flightcostapp.agent_run {job} ; }}"

    def test_check_and_install_the_isolated_entrypoint(self):
        with agent_entrypoint.use_reviewed_checkout(True):
            self.assertIn(b"ExecStart=/srv/fca/venv/bin/python -I -u -m flightcostapp.agent_run charges",
                          self.config.read_bytes())
        self.verify.assert_called_once()
        self.reload.assert_called_once_with("daemon-reload")
        self.assertFalse(agent_entrypoint.check_layout())

    def test_failed_activation_restores_the_prior_entrypoint(self):
        with self.assertRaisesRegex(ValueError, "activation failed"):
            with agent_entrypoint.use_reviewed_checkout(True):
                raise ValueError("activation failed")
        self.assertFalse(self.config.exists())
        self.assertEqual(self.reload.call_count, 2)
        self.assertEqual(len(agent_entrypoint.check_layout()), len(agent_entrypoint.JOBS))

    def test_unexpected_start_command_leaves_existing_units_untouched(self):
        self.show.side_effect = lambda unit, name: (
            "{ argv[]=/bin/false ; }" if name == "ExecStart" else self.property(unit, name)
        )
        with self.assertRaisesRegex(ValueError, "Unexpected agent start command"):
            with agent_entrypoint.use_reviewed_checkout(True):
                self.fail("deployment must stop before changing units")
        self.assertFalse(self.config.exists())
        self.reload.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
