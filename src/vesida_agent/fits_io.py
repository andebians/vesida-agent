"""I-01 FITS frame serialization validated against opta-pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from astropy.io import fits
from opta_pipeline.ingest import validate_header

if TYPE_CHECKING:
    from vesida_agent.capture.base import CapturedFrame


def frame_to_fits_hdu(frame: CapturedFrame) -> fits.PrimaryHDU:
    """Build an I-01 compliant 16-bit unsigned PrimaryHDU from a CapturedFrame."""
    data = np.asarray(frame.raw_u16, dtype=np.uint16)
    hdu = fits.PrimaryHDU(data=data)
    hdr = hdu.header
    hdr["DATE-OBS"] = (frame.date_obs, "Frame mid-exposure time (UTC, ISO 8601)")
    hdr["NODE-ID"] = (frame.node_id, "Vesida station / node identifier")
    hdr["EXPTIME"] = (float(frame.exptime_s), "Exposure duration [s]")
    hdr["INSTRUME"] = (frame.instrume, "Camera / sensor identifier")
    hdr["GAIN"] = (float(frame.gain_e_adu), "Electrons per ADU")
    hdr["TEMP"] = (float(frame.temp_c), "Sensor/host temperature [deg C]")
    hdr["FRAME-ID"] = (int(frame.frame_id), "Monotonic node frame sequence number")
    hdr["TIMESRC"] = (frame.time_source, "Clock source used for DATE-OBS")
    validate_header(hdr)
    return hdu


def write_i01_fits(frame: CapturedFrame, path: str | Path) -> Path:
    """Write a single I-01 FITS file to disk."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    hdu = frame_to_fits_hdu(frame)
    hdu.writeto(out, overwrite=True)
    return out
