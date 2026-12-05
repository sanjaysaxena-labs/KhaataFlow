from datetime import datetime, timedelta

import pytest

from khaataflow.service import KhaataFlowService


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 5, 11, 0, 0)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(clock):
    return KhaataFlowService(now=clock)
