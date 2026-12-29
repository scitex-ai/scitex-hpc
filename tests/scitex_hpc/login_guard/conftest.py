"""The quota command of the site, which the package itself does not hold."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def quota_hint():
    os.environ["SCITEX_HPC_QUOTA_HINT"] = "show-quota example-project"
    yield os.environ["SCITEX_HPC_QUOTA_HINT"]
    del os.environ["SCITEX_HPC_QUOTA_HINT"]
