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


def _as_root_in_another_home(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", str(tmp_path))
    ran = []
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: ran.append(a) or None)
    return ran


def test_as_root_every_whenthen_call_is_refused_before_it_runs(monkeypatch, tmp_path):
    """Review of #128: `-m` runs a module from the working folder; the store is under HOME."""
    ran = _as_root_in_another_home(monkeypatch, tmp_path)
    for call in (install.whenthen_available, lambda: install._whenthen("show", "x")):
        with pytest.raises(ValueError, match="not root's home"):
            call()
    for every in (30, 300):  # under a minute too: whenthen's intent-add wrote first
        with pytest.raises(ValueError, match="not root's home"):
            install.install_schedule(every=every, use_whenthen=True, dry_run=True)
    assert ran == []


def test_as_root_schedule_status_reports_the_refusal_and_runs_nothing(monkeypatch, tmp_path):
    ran = _as_root_in_another_home(monkeypatch, tmp_path)
    monkeypatch.setattr(install, "_os_timer_present", lambda: False)
    status = install.schedule_status()
    assert status["scheduler"] is None and "not root's home" in status["refused"]
    assert ran == []


def test_as_root_a_whenthen_data_dir_is_refused(monkeypatch, tmp_path):
    import pwd

    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", pwd.getpwuid(0).pw_dir)
    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="WHENTHEN_DATA_DIR"):
        install.refuse_whenthen_as_root()


def test_every_python_m_hatchway_starts_runs_with_safe_path(monkeypatch):
    """`-P`: a module in the working folder never shadows whenthen or the gate."""
    seen = []
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda argv, **k: (
            seen.append(argv) or install.subprocess.CompletedProcess(argv, 0, "{}", "")
        ),
    )
    install.whenthen_available()
    install._whenthen("show", "x")
    assert [a[1:4] for a in seen] == [["-P", "-m", "whenthen"]] * 2
