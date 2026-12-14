"""The snapshot schedule: handed to whenthen when it is there, launchd/systemd otherwise."""

import json

import pytest

from hatchway import install, jobs


@pytest.fixture(autouse=True)
def _a_plain_user(monkeypatch):
    """These tests run under a temporary HOME: as a plain user, whoever runs the suite."""
    monkeypatch.setattr(jobs, "effective_uid", lambda: 1000)


class FakeWhenthen:
    def __init__(self, fail_add=False):
        self.calls, self.fail_add = [], fail_add

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "add":
            if self.fail_add and "--dry-run" not in args:
                return 1, "boom"
            return 0, {"echo": "hatchway-snapshot: runs x every 5m"}
        if args[0] == "show":
            return 0, {"state": "active", "when": "every 5m", "next": "soon", "last": "ok"}
        return 0, {}


def _setup(monkeypatch, tmp_path, *, whenthen=True, fail_add=False):
    fake = FakeWhenthen(fail_add)
    monkeypatch.setattr(install, "_whenthen", fake)
    monkeypatch.setattr(install, "whenthen_available", lambda **k: whenthen)
    stopped = []
    monkeypatch.setattr(install, "_stop_os_timer", lambda: stopped.append(1) or ["/old.plist"])
    monkeypatch.setattr(install, "_os_timer_present", lambda: False)
    return fake, stopped


def test_with_whenthen_registers_one_job_and_stops_the_old_timer(monkeypatch, tmp_path):
    fake, stopped = _setup(monkeypatch, tmp_path)
    res = install.install_schedule(every=300, quote="q", source="s")
    assert res["scheduler"] == "whenthen" and res["job"] == "hatchway-snapshot"
    adds = [c for c in fake.calls if c[0] == "add" and "--dry-run" not in c]
    assert len(adds) == 1
    assert adds[0][adds[0].index("--every") + 1] == "5m"
    assert stopped == [1]
    assert any(c[0] == "run" for c in fake.calls)


def test_without_whenthen_it_writes_the_units(monkeypatch, tmp_path):
    fake, _ = _setup(monkeypatch, tmp_path, whenthen=False)
    res = install.install_schedule(every=300, dry_run=True)
    assert res["dry_run"] and "scheduler" not in res and not fake.calls


def test_a_failed_add_puts_the_old_timer_back(monkeypatch, tmp_path):
    _fake, _ = _setup(monkeypatch, tmp_path, fail_add=True)
    restored = []
    real = install.install_schedule
    monkeypatch.setattr(
        install,
        "install_schedule",
        lambda **k: restored.append(k) if k.get("use_whenthen") is False else real(**k),
    )
    res = install.schedule_via_whenthen(every=300)
    assert res["restored"] and restored


def test_status_reads_the_job(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    st = install.schedule_status()
    assert st["scheduler"] == "whenthen" and st["state"] == "active"


def test_the_vocabulary_entry_is_valid():
    d = json.loads(install.INTENT_FILE.read_text())
    assert d["key"] == "hatchway-snapshot" and "{python}" in d["command"]
