"""Effective-dating of master versions (FR-A06).

A future-dated approval must not leave a window with no resolvable published
version: the currently-effective version stays published until the new one
becomes effective, then resolution switches automatically by version_no.

Runs against an isolated per-test database so it never pollutes the shared
master-config DB other tests read (engine functions all take the session).
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from cam.common.db import make_engine, make_session_factory, utcnow
from cam.services.master_config import engine
from cam.services.master_config.models import Base


@pytest.fixture
def session_factory(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    return make_session_factory(eng)


def _publish_v1(db, key):
    item, v1 = engine.create_item(db, "codelist", key, {"entries": [{"code": "a", "label": "A"}]},
                                  "v1", "admin1")
    engine.submit(db, v1, "admin1")
    engine.approve(db, item, v1, "admin2")
    return item, v1


def test_future_dated_approval_leaves_no_gap(session_factory):
    with session_factory() as db:
        item, v1 = _publish_v1(db, "eff-future")
        future = utcnow() + timedelta(days=30)
        v2 = engine.add_version(db, item, {"entries": [{"code": "b", "label": "B"}]},
                                "v2", "admin1", effective_from=future)
        engine.submit(db, v2, "admin1")
        engine.approve(db, item, v2, "admin2")
        db.commit()

        current = engine.published_version(db, item)          # "now"
        assert current is not None and current.version_no == 1  # no gap — v1 still effective
        assert v1.status == "published" and v2.status == "published"  # v1 not prematurely retired

        after = engine.published_version(db, item, at=future + timedelta(days=1))
        assert after.version_no == 2                           # v2 takes over once effective


def test_immediate_approval_retires_previous(session_factory):
    with session_factory() as db:
        item, v1 = _publish_v1(db, "eff-immediate")
        v2 = engine.add_version(db, item, {"entries": [{"code": "b", "label": "B"}]},
                                "v2", "admin1")  # no effective_from -> effective now
        engine.submit(db, v2, "admin1")
        engine.approve(db, item, v2, "admin2")
        db.commit()
        assert v1.status == "retired" and v2.status == "published"
        assert engine.published_version(db, item).version_no == 2
