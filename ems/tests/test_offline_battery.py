"""An offline battery must cost one timeout, once, and never on the event loop."""
import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from ems.control.mode_controller import ModeController
from ems.freshness import FreshnessTracker
from ems.lifecycle import Lifecycle
from ems.sense import SIGNALS
from ems.sources.battery import MockBatteryDriver
from ems.sources.indevolt import IndevoltClusterReader
from ems.sources.live import LiveSource
from ems.sources.prices import MockPriceSource
from ems.web.api import create_app

AMS = ZoneInfo("Europe/Amsterdam")
OK = {"6002": 50, "6000": 0, "6001": 1000, "7101": 1, "606": 1000, "142": 5}


class Tower:
    def __init__(self, ip, *, wait=0.0, down=False, on_read=None):
        self.ip, self.wait, self.down, self.on_read = ip, wait, down, on_read
        self.reads = 0

    def read_keys(self, _keys):
        self.reads += 1
        if self.on_read:
            self.on_read()
        time.sleep(self.wait)
        if self.down:
            raise ConnectionError("offline")
        return OK


class Meter:
    def __init__(self, *, down=False, barrier=None):
        self.down, self.barrier, self.reads = down, barrier, 0

    def read(self):
        self.reads += 1
        if self.barrier:
            self.barrier.wait()
        if self.down:
            raise ConnectionError("offline")
        return {"active_power_w": 300.0, "total_gas_m3": 12.0}


def test_outage_longer_than_the_window_is_not_repeated_by_the_next_caller():
    t = [0.0]

    def timeout():
        t[0] += 10.5

    tower = Tower("a", down=True, on_read=timeout)
    reader = IndevoltClusterReader([tower], cache_seconds=10.0, clock=lambda: t[0])
    assert reader.read_towers()[0].online is False
    reader.read_towers()
    assert tower.reads == 1
    t[0] += 10.1  # after the window it tries again, so recovery is still noticed
    reader.read_towers()
    assert tower.reads == 2


def test_towers_are_read_side_by_side_in_order():
    barrier = threading.Barrier(2, timeout=5)  # passes only when both reads overlap
    reader = IndevoltClusterReader([Tower("a", on_read=barrier.wait),
                                    Tower("b", on_read=barrier.wait)])
    assert [t.ip for t in reader.read_towers()] == ["a", "b"]


def test_concurrent_callers_share_one_device_read():
    tower = Tower("a", wait=0.1)
    reader = IndevoltClusterReader([tower])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: reader.read_towers(), range(4)))
    assert tower.reads == 1


def test_meters_are_read_side_by_side():
    barrier = threading.Barrier(3, timeout=5)
    source = LiveSource(p1=Meter(barrier=barrier), solar=Meter(barrier=barrier),
                        car=Meter(barrier=barrier))
    _, fresh = source.read_sample()
    assert fresh == {"grid", "solar", "ev"}


def test_an_offline_p1_is_not_asked_twice_for_gas():
    p1 = Meter(down=True)
    sample, fresh = LiveSource(p1=p1).read_sample()
    assert p1.reads == 1
    assert sample.total_gas_m3 is None and fresh == set()


def _app(tower, freshness):
    return create_app(
        LiveSource(p1=Meter(), battery=IndevoltClusterReader([tower])),
        dry_run=True, dev_mode="mock", price_source=MockPriceSource(AMS), freshness=freshness,
        controller=ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True),
    )


def _tracker(soc_age: timedelta):
    fr = FreshnessTracker()
    fr.register(*SIGNALS)
    now = datetime.now(UTC)
    for s in SIGNALS:
        fr.mark(s, now - soc_age if s in ("soc", "battery") else now)
    return fr


def test_battery_plan_never_reads_the_battery_on_the_event_loop():
    loop_thread, readers = [], []
    tower = Tower("a", down=True, on_read=lambda: readers.append(threading.get_ident()))
    app = _app(tower, _tracker(timedelta()))

    async def go():
        loop_thread.append(threading.get_ident())
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            assert (await c.get("/api/battery-plan")).status_code == 200

    asyncio.run(go())
    assert readers and loop_thread[0] not in readers


def test_a_lasting_outage_still_falls_back_to_auto():
    app = _app(Tower("a", down=True), _tracker(timedelta(minutes=11)))
    control = app.state.control_service
    now = datetime.now(UTC)
    intent, reason, *_ = control.effective_intent(now)
    assert intent.value == "allow_self_consumption"
