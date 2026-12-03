from __future__ import annotations

from datetime import UTC, datetime

from vesida_agent.config import ScheduleConfig, SiteConfig
from vesida_agent.scheduler import evaluate_schedule


def test_schedule_modes_and_twilight() -> None:
    site = SiteConfig(name="zurich", latitude_deg=47.3769, longitude_deg=8.5417, elevation_m=408.0)

    noon = datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC)
    midnight = datetime(2026, 12, 21, 23, 0, 0, tzinfo=UTC)

    st_day = evaluate_schedule(site, ScheduleConfig(mode="twilight", sun_altitude_limit_deg=-12.0), noon)
    assert st_day.should_observe is False
    assert st_day.sun_altitude_deg > 40.0

    st_night = evaluate_schedule(site, ScheduleConfig(mode="twilight", sun_altitude_limit_deg=-12.0), midnight)
    assert st_night.should_observe is True
    assert st_night.sun_altitude_deg < -30.0

    assert evaluate_schedule(site, ScheduleConfig(mode="always"), noon).should_observe is True
    assert evaluate_schedule(site, ScheduleConfig(mode="manual"), midnight).should_observe is False
