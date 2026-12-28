"""DWD Open Data centre — ICON GRIB2 fetch over plain HTTPS.

DWD publishes ICON forecasts as uncompressed GRIB2 files over plain HTTPS (no
`.idx`, no SDK): one file per `(cycle, step, variable)`, and per member for the
ensembles. `DWDCentre` builds each variable's URL from the catalog
`url_template` and concatenates the files into a single `.grib2` — valid
because GRIB is a stream of self-describing messages.

Every ICON model is on its native **icosahedral** grid, a flat list of
triangular cells that is not a raster. `DWDCentre.fetch_grid` downloads the
matching cell centres, which `NWP` uses to put the values on a regular lat/lon
raster (see `earthlens.nwp._icosahedral`).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from earthlens.base import redact_url
from earthlens.nwp._helpers import grib_name
from earthlens.nwp.centres.base import _NWPCentre

if TYPE_CHECKING:
    import datetime as dt

    from earthlens.nwp.catalog import NWPModel

#: HTTP timeout (seconds) for one per-variable download.
_HTTP_TIMEOUT = 120

#: Streaming block size (bytes).
_CHUNK_SIZE = 1 << 20

#: First and last bytes of a GRIB message. An error page served with a 200
#: lacks the first; a download cut short lacks the last.
_GRIB_MAGIC = b"GRIB"
_GRIB_END = b"7777"

#: DWD's variables for the latitude and longitude of the cell centres.
_GRID_VARIABLES = ("CLAT", "CLON")


def _bytes_at(path: Path, offset: int, size: int) -> bytes:
    """Return `size` bytes of `path` starting at `offset`.

    Args:
        path: The file being assembled.
        offset: Byte offset to read from.
        size: How many bytes to read.

    Returns:
        bytes: The bytes, shorter when the file ends first.
    """
    with open(path, "rb") as handle:
        handle.seek(offset)
        return handle.read(size)


def _check_grib(path: Path, start: int, end: int, name: str, url: str) -> None:
    """Reject a download that is not whole GRIB messages.

    Each variable is checked on its own, so an error page for a later variable
    is caught even when the first one was good.

    Args:
        path: The file being assembled.
        start: Byte offset the variable's messages start at.
        end: Byte offset they end at.
        name: The variable, for the error message.
        url: Source URL, redacted into the error message.

    Raises:
        ValueError: When the body is empty, is not GRIB, or was cut short.
    """
    if end == start:
        raise ValueError(
            f"{redact_url(url)} returned an empty body for {name!r}: the GRIB2 "
            "would be missing it entirely. Retry the download."
        )
    head = _bytes_at(path, start, 8)
    if not head.startswith(_GRIB_MAGIC):
        raise ValueError(
            f"{redact_url(url)} did not return GRIB2 for {name!r}: the body "
            f"starts {head!r}, not {_GRIB_MAGIC!r}. The cycle or step is "
            "probably not published yet."
        )
    if _bytes_at(path, end - len(_GRIB_END), len(_GRIB_END)) != _GRIB_END:
        raise ValueError(
            f"{redact_url(url)} returned a truncated GRIB2 for {name!r}: it "
            f"does not end in {_GRIB_END!r}. Retry the download."
        )


class DWDCentre(_NWPCentre):
    """Direct-HTTPS fetcher for the DWD ICON models."""

    def fetch_one(
        self,
        model: NWPModel,
        cycle: dt.datetime,
        step: int,
        params: list[str],
        mirror: str,
        member: str | None = None,
        *,
        whole: bool = False,
    ) -> Path:
        """Download one file per variable into one GRIB2.

        Args:
            model: The resolved catalog row (carries `url_template` and
                the param -> DWD variable-token band map).
            cycle: The forecast cycle datetime (UTC).
            step: The forecast lead time in hours.
            params: The requested earthlens parameter names.
            mirror: Ignored — DWD serves from a single origin host
                (kept for interface parity with the other centres).
            member: Ensemble member id. Defaults to the first member of an
                ensemble model; ignored for a deterministic one.
            whole: Ignored — already whole-per-variable.

        Returns:
            pathlib.Path: One local `.grib2` holding every requested
                band's messages, on the model's native grid.

        Raises:
            ValueError: When the model has no `url_template` (not a
                direct-HTTPS model), or a response is not whole GRIB2.
            requests.HTTPError: When any variable's download fails — the
                partial file is removed first, so no truncated `.grib2`
                is left behind.
        """
        urls = {
            param: self._band_url(model, param, cycle, step, member) for param in params
        }
        return self._download(urls, grib_name(model.model_family, cycle, step, member))

    def fetch_grid(
        self, model: NWPModel, cycle: dt.datetime, member: str | None = None
    ) -> Path:
        """Download the cell centres of a model's icosahedral grid.

        Args:
            model: The resolved catalog row.
            cycle: The forecast cycle datetime (UTC).
            member: Ensemble member id, as for `fetch_one`. Every member is on
                the same grid.

        Returns:
            pathlib.Path: One local `.grib2` holding two messages, the
                latitudes then the longitudes, in the order of the values.

        Raises:
            ValueError: As for `fetch_one`.
            requests.HTTPError: As for `fetch_one`.
        """
        urls = {
            name: self._format_url(model, model.url_template, name, cycle, 0, member)
            for name in _GRID_VARIABLES
        }
        return self._download(urls, grib_name(f"{model.model_family}_grid", cycle, 0))

    def _download(self, urls: dict[str, str], filename: str) -> Path:
        """Stream every URL into one GRIB2 file.

        The file is written under a `.part` name and renamed once every
        download has succeeded, so a failure part-way leaves nothing behind.

        Args:
            urls: The URL of each variable, in the order to write them.
            filename: Name of the file in `save_dir`.

        Returns:
            pathlib.Path: The written file.
        """
        from earthlens.base.http import HttpClient

        client = HttpClient()
        out = self.save_dir / filename
        tmp = out.with_name(out.name + ".part")
        try:
            with open(tmp, "wb") as handle:
                for name, url in urls.items():
                    start = handle.tell()
                    response = client.get(url, timeout=_HTTP_TIMEOUT, stream=True)
                    try:
                        for block in response.iter_content(chunk_size=_CHUNK_SIZE):
                            handle.write(block)
                    finally:
                        response.close()
                    # The check opens the file again, so the buffered bytes
                    # have to reach disk first.
                    handle.flush()
                    _check_grib(tmp, start, handle.tell(), name, url)
            tmp.replace(out)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return out

    @classmethod
    def _band_url(
        cls,
        model: NWPModel,
        param: str,
        cycle: dt.datetime,
        step: int,
        member: str | None = None,
    ) -> str:
        """Build the DWD URL for one band — single-level or pressure-level.

        A surface band token is a bare DWD variable (`"T_2M"`) and uses the
        model's `url_template`. A pressure-level token uses the
        `VAR@level` convention (`"T@850"`, in hPa) and the `pl_url_template`
        in `request_options`, which additionally takes `{level}` (hPa) or
        `{level_pa}` (Pa, what DWD's folders are named by).

        Args:
            model: The resolved catalog row.
            param: The requested earthlens parameter name.
            cycle: The forecast cycle datetime (UTC).
            step: The forecast lead time in hours.
            member: Ensemble member id, as for `fetch_one`.

        Returns:
            str: The fully-formatted `.grib2` URL.

        Raises:
            ValueError: When a pressure-level band is requested but the
                row has no `pl_url_template`, or the row has no
                single-level `url_template` for a surface band.

        Examples:
            - A pressure level is given in hPa and requested in Pa:
                ```python
                >>> import datetime as dt
                >>> from earthlens.nwp import Catalog
                >>> from earthlens.nwp.centres.dwd import DWDCentre
                >>> model = Catalog().get_model("icon-eu")
                >>> run = dt.datetime(2026, 12, 27, 6)
                >>> url = DWDCentre._band_url(model, "temperature_850hPa", run, 3)
                >>> url.split("/nwp/")[1]
                'v1/m/icon-eu/p/T/lvt1/100/lv1/85000/r/2026-12-27T06%3A00/s/PT003H00M.grib2'

                ```
            - An ensemble member has its own folder:
                ```python
                >>> import datetime as dt
                >>> from earthlens.nwp import Catalog
                >>> from earthlens.nwp.centres.dwd import DWDCentre
                >>> model = Catalog().get_model("icon-eps")
                >>> run = dt.datetime(2026, 12, 27, 6)
                >>> url = DWDCentre._band_url(model, "temperature_2m", run, 0, "7")
                >>> url.split("/nwp/")[1]
                'v1/m/icon-eps/p/T_2M/r/2026-12-27T06%3A00/e/07/s/PT000H00M.grib2'

                ```
        """
        variable, _, level = model.bands[param].partition("@")
        levels: dict[str, Any] = {}
        template = model.url_template
        if level:
            template = model.request_options.get("pl_url_template")
            if not template:
                raise ValueError(
                    f"model {model.model_family!r} has no 'pl_url_template' in "
                    f"request_options for pressure-level band {param!r}."
                )
            levels = {"level": level, "level_pa": int(level) * 100}
        return cls._format_url(model, template, variable, cycle, step, member, **levels)

    @staticmethod
    def _format_url(
        model: NWPModel,
        template: str | None,
        variable: str,
        cycle: dt.datetime,
        step: int,
        member: str | None,
        **levels: Any,
    ) -> str:
        """Fill in one URL template.

        Args:
            model: The resolved catalog row.
            template: The URL template.
            variable: The DWD variable, e.g. `"T_2M"`.
            cycle: The forecast cycle datetime (UTC).
            step: The forecast lead time in hours.
            member: Ensemble member id, or `None` for the model's first.
            **levels: The pressure-level fields, when there are any.

        Returns:
            str: The URL.

        Raises:
            ValueError: When there is no template.
        """
        if not template:
            raise ValueError(
                f"model with backend {model.backend!r} has no url_template; "
                "a direct-HTTPS centre needs one."
            )
        if member is None and model.members:
            member = model.members[0]
        return cast(
            "str",
            template.format(
                cycle=cycle,
                date=cycle,
                step=step,
                var=variable,
                var_lc=variable.lower(),
                member=int(member) if member and member.isdigit() else member,
                **levels,
            ),
        )
