"""Shared test setup: run as a plain user, as CI does, whoever runs the suite.

As root, the CLI and ``setup`` refuse any ``HOME`` that is not root's own and replace the
environment (``install.root_environment``); every test uses a temporary ``HOME``. A test
about root's behaviour sets ``jobs.effective_uid`` itself, which wins over this.
"""

import os

import pytest

from hatchway import jobs


@pytest.fixture(autouse=True)
def _a_plain_user(monkeypatch):
    if jobs.effective_uid() == 0:
        monkeypatch.setattr(jobs, "effective_uid", lambda: os.getuid() or 65534)
