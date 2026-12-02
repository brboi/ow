"""The documented voip dev setup, end to end: one multi-stack root, two code-only stacks, one stack run by its own command."""

from __future__ import annotations

import sys
import time
import tomllib

from ow.core.paths import repos_dir
from tests.conftest import add_repo, route_github

_DEV_PY = """\
import sys, time
if sys.argv[1:] == ["status", "--ow"]:
    print("running\\tclient\\thttp://localhost:8069")
    print("stopped\\thomer\\tdev sip up")
    sys.exit(0)
print("DEV UP", flush=True)
while True:
    time.sleep(0.1)
"""


def test_the_voip_dev_recipe_builds_and_runs_the_workspace(lab):
    add_repo(
        lab, "community", {"master": lab.odoo_files(series="master"), "18.0": lab.odoo_files(series="18.0")}, base="master"
    )
    add_repo(lab, "enterprise", {"master": {"voip/__manifest__.py": "{}"}}, base="master")
    add_repo(lab, "voip", {"master": {"dev.py": _DEV_PY}}, base="master")
    iap = lab.remote("iap-apps", {"18.0": {"iap_services/phone_service/__manifest__.py": "{}"}}, head="18.0")
    lab.remote("upgrade-util", {"master": {"src/util/__init__.py": ""}}, head="master")
    route_github(odoo=iap.parent)
    root = lab.home / "devodoo"
    root.mkdir()

    def ow(*args: str) -> str:
        result = lab.ow(*args, cwd=root)
        assert result.exit_code == 0, f"ow {' '.join(args)}: {result.stderr}{result.stdout}"
        return result.stdout

    ow("init", "--multi-stack")
    ow("add", "-s", "odoo", "enterprise@master", "-c", "run.enabled=false")
    ow("add", "-s", "phone_service", "iap-apps@18.0", "upgrade-util", "-c", "run.enabled=false")
    ow(
        "add", "-s", "voip", "voip@master",
        "-c", f"run.command={sys.executable} voip/dev.py run",
        "-c", "run.stop_timeout=120",
        "-c", f"run.status={sys.executable} voip/dev.py status --ow",
    )

    stacks = tomllib.loads((root / ".ow" / "config.toml").read_text())["stacks"]
    assert stacks["odoo"]["run"] == {"enabled": False}
    assert stacks["phone_service"]["run"] == {"enabled": False}
    assert stacks["voip"]["run"]["stop_timeout"] == 120
    assert {name: set(stack["repos"]) for name, stack in stacks.items()} == {
        "odoo": {"community", "enterprise"},
        "phone_service": {"community", "iap-apps", "upgrade-util"},
        "voip": {"voip"},
    }
    # The core of phone_service follows iap's series, and its odoorc knows upgrade-util.
    assert lab.git(root / "phone_service" / "community", "rev-parse", "HEAD") == lab.sha(
        repos_dir() / "community.git", "refs/remotes/origin/18.0"
    )
    assert f"upgrade_path = {(root / 'phone_service' / 'upgrade-util' / 'src').resolve()}" in (
        root / "phone_service" / "odoorc"
    ).read_text()

    started = ow("run")
    try:
        assert "odoo           (not run: run.enabled = false)" in started
        assert "phone_service  (not run: run.enabled = false)" in started
        assert "voip           -" in started
        log = root / ".ow" / "logs" / "voip.log"
        deadline = time.monotonic() + 5
        while "DEV UP" not in (log.read_text() if log.exists() else "") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert "DEV UP" in log.read_text()

        status = ow("status")
        assert "# voip: client running http://localhost:8069" in status
        assert "# voip: homer stopped dev sip up" in status
    finally:
        lab.ow("stop", cwd=root)
