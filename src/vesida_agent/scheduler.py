"""Site twilight / observing window scheduler."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, get_sun
from astropy.time import Time

from vesida_agent.config import ScheduleConfig, SiteConfig


@dataclass(frozen=True)
class ScheduleStatus:
    mode: str
    should_observe: bool
    sun_altitude_deg: float
    sun_altitude_limit_deg: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_sun_altitude_deg(site: SiteConfig, when_utc: datetime | None = None) -> float:
    """Compute geometric solar altitude [deg] at the site for the given UTC time."""
    dt = (when_utc or datetime.now(UTC)).astimezone(UTC)
    obstime = Time(dt)
    location = EarthLocation(
        lat=site.latitude_deg * u.deg,
        lon=site.longitude_deg * u.deg,
        height=site.elevation_m * u.m,
    )
    sun_altaz = get_sun(obstime).transform_to(AltAz(obstime=obstime, location=location))
    return float(sun_altaz.alt.deg)


def evaluate_schedule(
    site: SiteConfig,
    schedule: ScheduleConfig,
    when_utc: datetime | None = None,
) -> ScheduleStatus:
    sun_alt = compute_sun_altitude_deg(site, when_utc)
    if schedule.mode == "always":
        return ScheduleStatus(
            mode=schedule.mode,
            should_observe=True,
            sun_altitude_deg=round(sun_alt, 2),
            sun_altitude_limit_deg=schedule.sun_altitude_limit_deg,
            reason="Schedule mode is 'always'",
        )
    if schedule.mode == "manual":
        return ScheduleStatus(
            mode=schedule.mode,
            should_observe=False,
            sun_altitude_deg=round(sun_alt, 2),
            sun_altitude_limit_deg=schedule.sun_altitude_limit_deg,
            reason="Schedule mode is 'manual' (controlled via UI/API)",
        )
    dark_enough = sun_alt <= schedule.sun_altitude_limit_deg
    return ScheduleStatus(
        mode=schedule.mode,
        should_observe=dark_enough,
        sun_altitude_deg=round(sun_alt, 2),
        sun_altitude_limit_deg=schedule.sun_altitude_limit_deg,
        reason=(
            f"Sun at {sun_alt:.1f}° <= {schedule.sun_altitude_limit_deg:.1f}° (observing window open)"
            if dark_enough
            else f"Sun at {sun_alt:.1f}° > {schedule.sun_altitude_limit_deg:.1f}° (daylight/twilight)"
        ),
    )
