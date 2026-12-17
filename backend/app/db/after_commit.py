"""Run something once the transaction that caused it has really been committed.

Used by everything that announces a database change over a socket (notifications,
the public event stream): a change that is rolled back must never be announced,
and an announcement must not arrive before the row is visible to other sessions.

SQLAlchemy also fires ``after_commit`` when a SAVEPOINT is released. Work queued
inside ``session.begin_nested()`` therefore stays queued until the outer commit.
"""
from __future__ import annotations

import logging
from typing import Callable

from sqlalchemy import event
from sqlalchemy.orm import Session

logger = logging.getLogger("dronematrx.after_commit")
_KEY = "dmx_after_commit"


def after_commit(session: Session, fn: Callable[[], None]) -> None:
    tx = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_KEY, []).append((tx, fn))


def _within(tx, ancestor) -> bool:
    while tx is not None:
        if tx is ancestor:
            return True
        tx = tx.parent
    return False


@event.listens_for(Session, "after_commit")
def _run(session: Session) -> None:
    if session.in_nested_transaction():
        return  # a savepoint was released; the real commit is still to come
    for _tx, fn in session.info.pop(_KEY, None) or ():
        try:
            fn()
        except Exception:  # noqa: BLE001 - the change is stored; announcing it is best effort
            logger.exception("after-commit callback failed")


@event.listens_for(Session, "after_soft_rollback")
def _drop(session: Session, previous_transaction) -> None:
    """Full rollbacks and savepoint rollbacks: forget what was queued inside them."""
    pending = session.info.get(_KEY)
    if pending:
        session.info[_KEY] = [(tx, fn) for tx, fn in pending if not _within(tx, previous_transaction)]
