"""Shared test setup: run as a plain user, as CI does, whoever runs the suite.

As root, the CLI and ``setup`` refuse any ``HOME`` that is not root's own and replace the
environment (``install.root_environment``); every test uses a temporary ``HOME``. A test
about root's behaviour sets ``jobs.effective_uid`` itself, which wins over this, or is
marked ``real_uid`` to run with the real one.
"""

import os

import pytest

from hatchway import jobs


def pytest_configure(config):
    config.addinivalue_line("markers", "real_uid: run with this process's own user id")


@pytest.fixture(autouse=True)
def _a_plain_user(request, monkeypatch):
    if request.node.get_closest_marker("real_uid"):
        return  # a test of what root really does (it is skipped unless run as root)
    if jobs.effective_uid() == 0:
        monkeypatch.setattr(jobs, "effective_uid", lambda: os.getuid() or 65534)
