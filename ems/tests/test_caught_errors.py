"""Errors the code catches and carries on from are counted per part (review point 12)."""
from __future__ import annotations

import logging

from ems.caught_errors import CAUGHT_ERRORS, CaughtErrors


def _counts() -> dict[str, int]:
    return {p["part"]: p["count"] for p in CAUGHT_ERRORS.snapshot()["parts"]}


def test_a_handler_is_counted_even_when_its_level_is_off():
    CAUGHT_ERRORS.reset()
    log = logging.getLogger("ems.test.quiet")
    log.setLevel(logging.ERROR)
    for _ in range(3):
        try:
            raise ValueError("token=secret")
        except ValueError:
            log.debug("ignored", exc_info=True)
    row = CAUGHT_ERRORS.snapshot()["parts"][0]
    assert (row["part"], row["count"], row["last_type"]) == ("ems.test.quiet", 3, "ValueError")
    assert "secret" not in str(CAUGHT_ERRORS.snapshot())


def test_one_error_counts_once_and_normal_lines_do_not():
    CAUGHT_ERRORS.reset()
    log = logging.getLogger("ems.test.once")
    log.warning("nothing wrong")
    try:
        raise OSError("gone")
    except OSError as exc:
        log.warning("read failed (%s)", exc)
        log.debug("details", exc_info=True)
    log.info("after the handler")
    assert _counts() == {"ems.test.once": 1}


def test_other_packages_are_left_out(caplog):
    CAUGHT_ERRORS.reset()
    try:
        raise OSError("gone")
    except OSError:
        logging.getLogger("httpx.test").warning("failed", exc_info=True)
    assert _counts() == {}
    assert caplog.records[-1].funcName == "test_other_packages_are_left_out"


def test_the_busiest_part_comes_first():
    errors = CaughtErrors()
    for part in ("ems.a", "ems.b", "ems.b"):
        errors.note(part, RuntimeError())
    snapshot = errors.snapshot()
    assert snapshot["total"] == 3
    assert [p["part"] for p in snapshot["parts"]] == ["ems.b", "ems.a"]
