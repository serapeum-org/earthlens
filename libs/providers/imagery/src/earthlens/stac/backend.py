"""STAC-API + COG backend (gridded raster output) over multiple endpoints.

`STAC(AbstractDataSource)` is one unified backend over the STAC-API + COG
providers — Microsoft Planetary Computer, Copernicus Data Space (CDSE), and
Earth Search (Element 84 / AWS) — which all speak STAC API v1 and differ only
in **asset signing**. A request is `variables={collection_key: [asset, ...]}`
plus a bbox + date window; the backend searches the endpoint, mosaics the
matched items to the bbox per acquisition date, and writes one Cloud-Optimized
GeoTIFF per `(collection, date)` to `path`.

The GIS heavy lifting lives in pyramids (per the pyramids/earthlens split):
`pyramids.stac.open_client` / `resolved_href` / `read_extension_metadata`,
`pyramids.dataset.merge`'s `merge_rasters` / `stack_bands(align=True)`,
`Dataset.spatial.crop`, and `pyramids.dataset.cog.write_cog`. earthlens owns the
provider signers (`earthlens.stac.signers` — Planetary Computer / Earthdata /
CDSE bearer / CDSE S3; the generic `Signer` protocol + `anonymous` /
`aws-requester-pays` signers come from `pyramids.stac`), the endpoint ×
collection × asset catalog, and the search→load→write orchestration. There is
no `odc-stac` / `stackstac` dependency.

`OUTPUT_KIND = "raster"`, so the `EarthLens` facade forwards
`aggregate=AggregationConfig(...)` to `download()` rather than rejecting it.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from loguru import logger
from shapely import make_valid
from shapely.affinity import translate
from shapely.errors import ShapelyError
from shapely.geometry import box, shape

from earthlens.base import (
    CADENCE_ALIASES,
    AbstractDataSource,
    AuthenticationError,
    LazyClientMixin,
    OutputKind,
    RemoteProduct,
    SpatialExtent,
    TemporalExtent,
    crop_to_aoi,
    safe_filename,
    window_labels,
)
from earthlens.base.raster import close_quietly

if TYPE_CHECKING:
    from earthlens.aggregate import AggregationConfig
    from earthlens.stac.catalog import Catalog, Endpoint


#: Smallest overlap an item's footprint must share with the AOI to be worth
#: reading, as a fraction of whichever of the two is *smaller*.
#:
#: A STAC `/search` can only filter candidates by their *bbox*. A footprint that
#: sits at an angle to the lon/lat grid — a Landsat scene's is about 0.68 of its
#: own bbox, measured on live `landsat-c2l2-sr` items — therefore passes the bbox
#: filter while its geometry can miss the AOI completely. A hairline overlap along
#: one edge is no more useful: it crops to a sliver a few pixels wide. Measured
#: against DEAfrica `wofs_ls` over a 0.25 deg^2 AOI, the genuine hairlines covered
#: 9.0e-06 and 2.9e-05 of it, i.e. 11x and 3.4x under this bound.
#:
#: The fraction is of the *smaller* geometry, which is what makes the measure
#: scale-free. Against the AOI alone it inverts as soon as the AOI outgrows one
#: scene: a tile wholly inside a continental AOI covers all of itself but a
#: negligible share of the AOI, so a fraction-of-AOI floor rejects every tile of
#: a legitimate mosaic once the AOI passes roughly 10,000 scene areas (NAIP over
#: CONUS, Sentinel-2 near-globally). A hairline, by contrast, covers almost none
#: of either geometry and is still dropped.
#:
#: One consequence is deliberate: a footprint that is itself tiny and lies wholly
#: inside the AOI covers all of itself and is kept, because its whole extent is
#: the only data that item has to offer. What the floor drops is an overlap that
#: is negligible against *both* geometries — a large scene merely grazing the
#: AOI's edge, which is the shape the DEAfrica hairlines took.
#:
#: Both areas are planar squared degrees, so the ratio carries the `cos(lat)`
#: distortion of the lon/lat plane and is not a true-area measure. Where the
#: footprint is the smaller geometry the distortion largely cancels, since the
#: intersection and the footprint occupy the same latitudes. Where the AOI is the
#: smaller one it does not: a 120-degree-tall AOI weights its equatorial rows
#: about twice its 60-degree rows, while the intersection may sit entirely in one
#: band, so a high-latitude overlap is measured against an AOI area inflated by
#: the tropics and is judged more harshly than the same overlap at the equator.
#: The floor is three to four orders below any plausible real coverage, so this
#: never decides a realistic case; it would have to be tightened a long way
#: before an equal-area projection were worth the cost.
_MIN_OVERLAP_FRACTION = 1e-4

#: How many bbox-matched candidates a search may examine before giving up.
#:
#: `max_items` cannot be passed through to the API, because the truncation happens
#: on bbox order before the footprint screen runs — that is the defect this
#: module's screen exists to fix. But dropping any bound removes
#: `pystac_client`'s only stop (`ItemSearch.pages_as_dicts` returns early just
#: `if self._max_items`; the truncation is client-side in that method, not
#: server-side), so a search whose early pages hold nothing covering would page a
#: whole catalogue.
#:
#: This budget is therefore deliberately *not* derived from `max_items`. Scaling
#: it by the cap reintroduces exactly the bug above at a new threshold: a request
#: for one item would examine only a handful of candidates and miss a covering
#: scene sitting behind them. It is a safety valve against runaway paging, sized
#: so that reaching it means something is unusual about the request rather than
#: about the cap, and the caller can raise it with `max_candidates=`.
_DEFAULT_MAX_CANDIDATES = 2000


class STAC(LazyClientMixin, AbstractDataSource):
    """Unified STAC-API + COG backend (Planetary Computer / CDSE / Earth Search).

    Attributes:
        OUTPUT_KIND: `"raster"` — writes COGs; the facade forwards
            `aggregate=` (a multi-date pull composes with the aggregator).
    """

    OUTPUT_KIND: OutputKind = "raster"

    #: Wires the temporal reducer (ARC-1).
    SUPPORTS_AGGREGATE = True

    #: Clips to the exact polygon when `aoi=` carries one, not just its bbox.
    SUPPORTS_POLYGON_AOI = True

    def __init__(
        self,
        start: str,
        end: str,
        variables: dict[str, list[str]],
        lat_lim: list[float],
        lon_lim: list[float],
        temporal_resolution: str = "daily",
        path: Path | str | None = None,
        fmt: str = "%Y-%m-%d",
        endpoint: str | None = None,
        resolution: float | None = None,
        epsg: int | None = None,
        chunks: int | None = None,
        region: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        username: str | None = None,
        password: str | None = None,
        token: str | None = None,
        client_id: str | None = None,
        max_items: int | None = None,
        min_overlap_fraction: float = _MIN_OVERLAP_FRACTION,
        max_candidates: int | None = _DEFAULT_MAX_CANDIDATES,
    ):
        """Initialise a STAC backend instance.

        Args:
            start: Inclusive start date string (parsed with `fmt`).
            end: Inclusive end date string.
            variables: `{collection_key: [asset_or_band, ...]}` — the logical
                collection key resolves to the endpoint's actual collection id
                via the catalog aliases; an empty asset list falls back to the
                collection's `default_assets`.
            lat_lim: `[lat_min, lat_max]` in degrees.
            lon_lim: `[lon_min, lon_max]` in degrees.
            temporal_resolution: Advisory cadence label; the search window is
                `start/end` and items are grouped by acquisition date.
            path: Output directory (created by the parent class).
            fmt: `strptime` format for `start` / `end`.
            endpoint: Endpoint key (`"planetary-computer"`, `"cdse"`,
                `"earth-search"`). Defaults to the home endpoint of the first
                requested collection.
            resolution: Optional output ground sample distance in metres.
            epsg: Optional output EPSG code.
            chunks: Optional COG tiling hint (reserved).
            region: Optional AWS region for requester-pays / S3 endpoints.
            access_key: CDSE S3 access key (else `CDSE_S3_ACCESS_KEY`).
            secret_key: CDSE S3 secret key (else `CDSE_S3_SECRET_KEY`).
            username: Bearer-signer username for an `earthdata` / `cdse`
                endpoint (else `EARTHDATA_USERNAME` / `CDSE_USERNAME`).
            password: Bearer-signer password for an `earthdata` / `cdse`
                endpoint (else `EARTHDATA_PASSWORD` / `CDSE_PASSWORD`).
            token: Pre-minted Earthdata bearer token for an `earthdata`
                endpoint (else `EARTHDATA_TOKEN` / `EARTHDATA_PAT`).
            client_id: Keycloak client id for a `cdse` bearer endpoint
                (defaults to `cdse-public` in the signer).
            max_items: Optional cap on the number of items per collection
                search (mainly for tests / smoke pulls). Counts items that can
                actually contribute pixels: candidates whose footprint misses the
                AOI are dropped before the cap is applied, so `max_items=1` is
                the first *covering* scene rather than whatever the API lists
                first. `None` means no cap; a value below 1 is rejected.
            min_overlap_fraction: How much of the smaller of the footprint and
                the AOI their overlap must cover for an item to be read. Defaults
                to `0.0001` (0.01% of the smaller geometry); `0` turns the
                footprint screen off completely, keeping every item the API
                matched.
            max_candidates: How many bbox-matched candidates a search may examine
                per `(collection, bbox)` before giving up, as a bound on paging a
                large catalogue. Defaults to `2000`; `None` removes the bound.
                Deliberately independent of `max_items` — see
                `_DEFAULT_MAX_CANDIDATES`.

        Raises:
            ValueError: When `max_items` is given and is less than 1, when
                `min_overlap_fraction` is outside `[0, 1]`, or when
                `max_candidates` is given and is less than 1.
        """
        self._endpoint = endpoint
        self._resolution = resolution
        self._epsg = epsg
        self._chunks = chunks
        self._region = region
        self._access_key = access_key
        self._secret_key = secret_key
        self._username = username
        self._password = password
        self._token = token
        self._client_id = client_id
        if max_items is not None and (
            isinstance(max_items, bool) or not isinstance(max_items, int)
        ):
            raise ValueError(f"max_items must be an int or None, got {max_items!r}")
        if max_items is not None and max_items < 1:
            # `0` used to reach pystac_client, where `if self._max_items` makes it
            # falsy and therefore means "no cap"; the client-side cap now reads it
            # as "stop after the first kept item". Neither reading is defensible,
            # so reject it rather than silently picking one.
            raise ValueError(
                f"max_items must be None (no cap) or at least 1, got {max_items}"
            )
        if isinstance(min_overlap_fraction, bool) or not isinstance(
            min_overlap_fraction, (int, float)
        ):
            raise ValueError(
                f"min_overlap_fraction must be a number, got {min_overlap_fraction!r}"
            )
        if not 0.0 <= min_overlap_fraction <= 1.0:
            raise ValueError(
                "min_overlap_fraction must be between 0 and 1, got "
                f"{min_overlap_fraction}"
            )
        if max_candidates is not None and (
            isinstance(max_candidates, bool)
            or not isinstance(max_candidates, int)
            or max_candidates < 1
        ):
            raise ValueError(
                "max_candidates must be None (no bound) or an int of at least 1, "
                f"got {max_candidates!r}"
            )
        self._max_items = max_items
        self._min_overlap_fraction = float(min_overlap_fraction)
        self._max_candidates = max_candidates
        # Stored before super().__init__ because the base constructor calls
        # _initialize() (which needs the request) before it sets self.vars.
        self._variables = variables
        # Non-crossing AOI sub-bboxes; populated by _create_grid (one box, or
        # two when the request crosses the antimeridian).
        self._aoi_bboxes: list[tuple[float, float, float, float]] = []
        #: Set by `_search`: the API matched candidates but the footprint screen
        #: dropped every one. `download` turns that into an error; `search` /
        #: `count` / `preview` keep their documented empty result.
        self._screened_out = False
        #: Set by `_search`: the `(collection, bbox)` pairs whose candidate budget
        #: ran out before the list ended, so "nothing covers the AOI" was never
        #: established for them. `download` reports this cause in preference to
        #: `_screened_out`, because the remedy is different.
        self._budget_exhausted: list[tuple[str, tuple[float, ...]]] = []
        # Filled by _fetch: (collection_key, date, half index, path) per COG.
        self._written: list[tuple[str, str, int, Path]] = []
        self._catalog: Catalog | None = None
        self._endpoint_obj: Endpoint | None = None
        self._signer: Any = None
        # Per-collection signer overrides, built on demand and cached by type.
        self._signer_cache: dict[str, Any] = {}
        super().__init__(
            start=start,
            end=end,
            variables=variables,
            temporal_resolution=temporal_resolution,
            lat_lim=lat_lim,
            lon_lim=lon_lim,
            fmt=fmt,
            path=path,
        )

    def _initialize(self) -> None:
        """Load the catalog and resolve the endpoint + signer (offline).

        Eager, network-free setup: validate the request, load the catalog,
        resolve the endpoint, and build the signer. Returns `None` — the
        STAC client itself is opened lazily on first access to
        `self.client` (see `_open_client`), so constructing the
        backend never opens a connection.

        Raises:
            ValueError: When `variables` is empty, names an endpoint /
                collection the catalog does not know, or mixes collections that
                are not all served by the chosen endpoint (one endpoint per
                request).
        """
        from earthlens.stac.catalog import Catalog
        from earthlens.stac.signers import build_signer

        if not self._variables:
            raise ValueError(
                "STAC requires variables={collection_key: [asset, ...]} with at "
                "least one collection."
            )
        self._catalog = Catalog()
        first_collection_key = next(iter(self._variables))
        if self._endpoint is None:
            self._endpoint = self._catalog.get_collection(first_collection_key).endpoint
        self._endpoint_obj = self._catalog.get_endpoint(self._endpoint)
        # All requested collections must be served by the chosen endpoint —
        # otherwise a later collection would silently search the wrong API.
        for col_key in self._variables:
            collection = self._catalog.get_collection(col_key)
            if (
                self._endpoint != collection.endpoint
                and self._endpoint not in collection.aliases
            ):
                raise ValueError(
                    f"collection {col_key!r} is not served by endpoint "
                    f"{self._endpoint!r} (home {collection.endpoint!r}, aliases "
                    f"{sorted(collection.aliases)}). Use one endpoint per request, "
                    "or pass endpoint= explicitly."
                )
        self._signer = build_signer(
            self._endpoint_obj.signer, **self._signer_credentials()
        )
        return None

    def _open_client(self) -> Any:
        """Open the STAC API client for the resolved endpoint (lazily).

        Called by `client` on first
        use, so the network round-trip `open_client` makes (reading the
        API's landing page) happens at `search()` / `download()` time
        rather than at construction.

        Returns:
            The opened STAC client, signed with the endpoint's signer.
        """
        from pyramids.stac import open_client

        assert self._endpoint_obj is not None  # set in _initialize
        return open_client(self._endpoint_obj.url, signer=self._signer)

    def _create_grid(self, lat_lim: list, lon_lim: list) -> SpatialExtent:
        """Build the search AOI bbox(es) and the WGS84 envelope.

        An antimeridian-crossing AOI is expressed the OGC way — `lon_lim`
        west-to-east with `west > east` (e.g. `[170, -170]` for a box straddling
        180 deg). `pyramids.feature.bbox.split_antimeridian` severs it into an
        eastern `(west, south, 180, north)` and a western `(-180, south, east,
        north)` half; the one or two resulting non-crossing sub-bboxes are
        stored on `self._aoi_bboxes` and are what `_search` queries and `_fetch`
        crops to. `self.space` is the gross WGS84 envelope — the raw box when it
        does not cross, or the full -180..180 longitude span when it does, since
        a `SpatialExtent` enforces `longitude_min <= longitude_max` and so cannot
        itself represent a crossing box.

        Args:
            lat_lim: `[lat_min, lat_max]` in degrees.
            lon_lim: `[west, east]` in degrees; `west > east` signals a
                crossing of the antimeridian.

        Returns:
            SpatialExtent: The gross WGS84 envelope of the request.
        """
        from pyramids.feature.bbox import split_antimeridian

        west, east = float(lon_lim[0]), float(lon_lim[1])
        south, north = float(lat_lim[0]), float(lat_lim[1])
        self._aoi_bboxes = split_antimeridian((west, south, east, north))
        envelope_lon = list(lon_lim) if west <= east else [-180.0, 180.0]
        return SpatialExtent.from_pairs(
            lat_lim=lat_lim, lon_lim=envelope_lon, resolution=self._resolution
        )

    def _check_input_dates(
        self, start: str, end: str, temporal_resolution: str, fmt: str
    ) -> TemporalExtent:
        """Parse the date window into a `TemporalExtent`."""
        return self._cadence_extent(
            start,
            end,
            fmt=fmt,
            cadence=temporal_resolution,
            accepted=CADENCE_ALIASES,
        )

    def _bboxes(self) -> list[tuple[float, float, float, float]]:
        """Return the search AOI bbox(es) (two when the AOI crosses 180 deg)."""
        return self._aoi_bboxes

    def _search(self) -> list[RemoteProduct]:
        """Search every requested collection for the bbox + window.

        A STAC search filters candidates by their bbox only, so an item whose
        footprint lies at an angle to the lon/lat grid can match the bbox while
        covering none of the AOI. Candidates are therefore screened with
        `_covers_aoi` before `max_items` is applied, which makes the cap count
        usable scenes. The API is asked for a bounded pool of candidates rather
        than for the cap itself (see `_DEFAULT_MAX_CANDIDATES`).

        Every `(collection, bbox)` pair reports what the screen did: a warning
        when the pair matched candidates and kept none, another when it stopped at
        the candidate budget, and a debug line otherwise.

        Neither outcome is an exception here — `search()`, `count()` and
        `preview()` all document an empty result — so each is recorded for
        `download` to fail on instead. They are kept apart because the remedies
        differ: `_screened_out` means the screen examined everything and nothing
        covered the AOI, while `_budget_exhausted` means it stopped looking, so
        nothing was established at all. Both are reset on entry, so a search that
        raises part-way leaves no verdict from the previous call.

        Returns:
            One `RemoteProduct` per matched item whose footprint covers the AOI;
            the pystac item, its acquisition date, the logical collection key,
            and the requested asset list ride on `metadata`. The empty list when
            nothing matched, when the screen dropped everything that did, or when
            the budget ran out before a covering item was found.
        """
        start = self.time.start_date.strftime("%Y-%m-%d")
        end = self.time.end_date.strftime("%Y-%m-%d")
        products: list[RemoteProduct] = []
        # Candidates the API returned, kept or dropped, so an all-dropped search
        # can be told apart from one the API matched nothing for.
        examined = 0
        # Reset both verdicts up front: they are read by `download` after this
        # method returns, so leaving a previous call's values in place would let a
        # search that failed part-way report the earlier outcome.
        self._screened_out = False
        self._budget_exhausted = []
        # Ask for one more than the budget, so consuming budget + 1 candidates is
        # what distinguishes "the bound truncated the list" from "the collection
        # happens to hold exactly this many".
        probe = None if self._max_candidates is None else self._max_candidates + 1
        assert self._catalog is not None  # set in _initialize
        assert self._endpoint is not None  # resolved in _initialize
        assert isinstance(self.vars, dict)  # STAC always uses the mapping form
        for collection_key, requested in self.vars.items():
            collection = self._catalog.get_collection(collection_key)
            assets = list(requested) or list(collection.default_assets)
            resolved_id = self._catalog.resolve(self._endpoint, collection_key)
            for bbox in self._bboxes():
                # The API is bounded by the candidate budget, never by `max_items`:
                # it can only filter on the item bbox, so letting the item cap
                # truncate the list would hand us scenes covering none of the AOI
                # and hide the ones that do.
                search = self.client.search(
                    collections=[resolved_id],
                    bbox=list(bbox),
                    datetime=f"{start}/{end}",
                    max_items=probe,
                )
                kept, seen = self._screen_pair(
                    search, collection_key, tuple(bbox), assets, probe, products
                )
                examined += seen
                self._report_pair(collection_key, tuple(bbox), kept, seen, probe)
        # `examined` with nothing kept is a data-availability outcome, not an
        # invalid request, so it stays an empty result here -- `search()`,
        # `count()` and `preview()` all document one. `download` turns it into an
        # error, where writing no pixels is actionable.
        #
        # A budget-truncated pair is deliberately excluded: there the screen did
        # not establish that nothing covers the AOI, only that it stopped looking,
        # so `download` must report that cause instead.
        self._screened_out = (
            bool(examined) and not products and not self._budget_exhausted
        )
        return products

    def _screen_pair(
        self,
        search: Any,
        collection_key: str,
        bbox: tuple[float, ...],
        assets: list[str],
        probe: int | None,
        products: list[RemoteProduct],
    ) -> tuple[int, int]:
        """Screen one `(collection, bbox)` search, appending what survives.

        Args:
            search: The search whose items to walk; it pages lazily, so stopping
                early fetches no page that is not needed.
            collection_key: The logical collection key, carried on each product.
            bbox: The AOI bbox this search covers.
            assets: The asset list the products should request.
            probe: The item bound the search was given (budget + 1), or `None`.
            products: The accumulating result list, appended to in place.

        Returns:
            How many items were kept and how many were examined.
        """
        aoi = box(*bbox)
        kept = 0
        seen = 0
        for item in search.items():
            seen += 1
            if not _covers_aoi(item, aoi, self._min_overlap_fraction):
                continue
            products.append(
                RemoteProduct(
                    id=getattr(item, "id", str(item)),
                    metadata={
                        "item": item,
                        "date": _acq_date(item),
                        "collection_key": collection_key,
                        "assets": assets,
                        "bbox": bbox,
                    },
                )
            )
            kept += 1
            if self._max_items is not None and kept >= self._max_items:
                break
        if probe is not None and seen >= probe:
            # Consuming budget + 1 candidates means the list did not end here, so
            # there may be covering items never examined. A collection holding
            # exactly `max_candidates` items stops one short of this and is
            # reported as the ordinary case.
            self._budget_exhausted.append((collection_key, bbox))
        return kept, seen

    def _report_pair(
        self,
        collection_key: str,
        bbox: tuple[float, ...],
        kept: int,
        seen: int,
        probe: int | None,
    ) -> None:
        """Log what the screen did for one `(collection, bbox)` pair.

        Reported per pair rather than once globally: a request whose eastern
        antimeridian half is wholly dropped still returns the western half, and
        that partial case is the one most in need of the diagnostic.

        Args:
            collection_key: The logical collection key.
            bbox: The AOI bbox this pair covers.
            kept: How many items survived the screen.
            seen: How many candidates were examined.
            probe: The item bound the search was given, or `None`.
        """
        if probe is not None and seen >= probe:
            logger.warning(
                f"STAC screen: {collection_key} {bbox} stopped after the "
                f"{self._max_candidates}-candidate budget with {kept} usable "
                "item(s) found; raise `max_candidates` to examine more, or "
                "narrow the AOI or date window"
            )
        if seen and not kept:
            logger.warning(
                f"STAC screen: {collection_key} {bbox} matched {seen} "
                "candidate(s) on bbox but none covers the AOI (a STAC search "
                "filters on the item bbox, which for a footprint lying at an "
                "angle to the lon/lat grid is larger than the scene itself)"
            )
        elif seen:
            logger.debug(
                f"STAC screen: {collection_key} {bbox} kept {kept}/{seen} candidate(s)"
            )

    def _fetch(self, products: list[RemoteProduct]) -> list[Path]:
        """Mosaic the matched items per `(collection, date)` and write COGs.

        Fetches each `(collection, date, bbox)` group through `_fetch_group`
        under the backend's `errors=` partial-failure policy (`self._errors`):
        a group whose mosaic / write fails is logged and skipped under
        `"warn"` / `"ignore"`, propagated under `"raise"`, while an
        `AuthenticationError` (a whole-endpoint credential failure, not one
        group's gap) is `fatal=` and propagates under every policy.

        Args:
            products: The list returned by `_search`.

        Returns:
            The written COG paths, one per `(collection, date)` group (the
            failed groups' paths absent under `"warn"` / `"ignore"`).
        """
        # (collection_key, date, half index, path) for each written COG, so
        # download(aggregate=) can group + window them without re-parsing names.
        self._written = []
        self._multi = len(self._aoi_bboxes) > 1
        assert self._catalog is not None  # set in _initialize
        assert self._endpoint is not None  # resolved in _initialize
        results, failures = self._run_items(
            list(_group_products(products)),
            self._fetch_group,
            errors=self._errors,
            label="mosaic",
            describe=_describe_group,
            fatal=(AuthenticationError,),
        )
        if failures and not results:
            # Every mosaic failed — a whole-service outage, not a per-mosaic
            # gap; re-raise rather than report it as an empty download.
            raise failures[0][1]
        logger.info(f"STAC download: {len(results)} COG(s) written to {self.root_dir}")
        return results

    def _fetch_group(
        self, item: tuple[tuple[str, str, tuple], list[RemoteProduct]]
    ) -> Path:
        """Mosaic + write one `(collection, date, bbox)` group — the `_run_items` hook.

        For the group: per requested band, collect the **signed** hrefs of the
        tiles covering the bbox — resolved through the signer's preferred
        `alternate-assets` mirror where it has one, since an endpoint's canonical
        href is not always the copy its credentials can read, and read through
        the endpoint's raster API where the files are private — reproject
        mismatched-CRS tiles to a common CRS (`merge_rasters` does not
        reproject), mosaic, stack the bands, crop to the AOI, and write one COG.
        The merge / stack calls run inside `CloudConfig(extra=signer.gdal_env())`
        because those helpers read URLs directly and have no signer hook.

        Args:
            item: One `((collection_key, date, bbox_key), group)` pair from
                `_group_products`.

        Returns:
            Path: The written COG for this group.
        """
        from pyramids.base.remote import CloudConfig
        from pyramids.dataset.cog import write_cog
        from pyramids.dataset.merge import merge_rasters

        (collection_key, date, bbox_key), group = item
        multi = self._multi
        # Per-collection signer (e.g. requester-pays for usgs-landsat) — its
        # GDAL env must be active for the remote reads inside merge_rasters.
        signer = self._signer_for(collection_key)
        with CloudConfig(extra=signer.gdal_env()):
            idx = self._aoi_bboxes.index(bbox_key) if multi else 0
            assets = group[0].metadata["assets"]
            band_paths: list[Path] = []
            band_names: list[str] = []
            target_crs = self._target_crs(group)
            nodata = self._nodata_for(collection_key, assets)
            # Endpoint-namespaced keys contain "/"; flatten for filenames so
            # they don't create phantom subdirectories.
            safe_key = safe_filename(collection_key)
            # Only the item lookup takes the endpoint's own key (CDSE splits
            # Sentinel-2 per resolution, so `B04` is `B04_10m` there).
            # `assets` itself stays in the catalog's naming, so the nodata
            # lookup and the written band names still match. Resolved once
            # for the whole list, which is the shape resolve_assets takes.
            item_keys = cast("Catalog", self._catalog).resolve_assets(
                cast("str", self._endpoint), collection_key, assets
            )
            for band, item_key in zip(assets, item_keys, strict=True):
                tmp = Path(self.root_dir) / f".{safe_key}_{band}_{date}_{idx}.tif"
                windows = tmp.with_suffix("")
                try:
                    # merge_rasters mosaics the tiles and, when dst_crs is given,
                    # reprojects mismatched-CRS tiles onto one grid in a single
                    # pass (multi-UTM Sentinel-2). A single tile is handled too.
                    merge_rasters(
                        self._band_sources(group, item_key, bbox_key, signer, windows),
                        str(tmp),
                        method="last",
                        dst_crs=target_crs,
                        no_data_value=nodata,
                    )
                finally:
                    shutil.rmtree(windows, ignore_errors=True)
                for name, path in _one_file_per_band(band, tmp):
                    band_names.append(name)
                    band_paths.append(path)
            stacked = self._stack_bands(band_paths, band_names, nodata)
            # One COG per (collection, date); a crossing AOI yields one per
            # half, suffixed _part0 (eastern) / _part1 (western).
            part = f"_part{idx}" if multi else ""
            target = Path(self.root_dir) / f"{safe_key}_{date}{part}.tif"
            # crop wants the bbox as a keyword in an explicit CRS; the AOI
            # is WGS84 while the mosaic is in the tiles' native CRS. A
            # polygon aoi= masks to the exact shape (see crop_to_aoi).
            write_cog(
                crop_to_aoi(stacked, self.space, bbox=list(bbox_key), touch=True),
                str(target),
            )
        self._written.append((collection_key, date, idx, target))
        _cleanup(band_paths)
        return target

    def _band_sources(
        self,
        group: list[RemoteProduct],
        item_key: str,
        bbox: tuple[float, float, float, float],
        signer: Any,
        windows: Path,
    ) -> list[str]:
        """Return a readable raster for each item of a group, for one asset.

        On most endpoints these are the asset hrefs, resolved and signed. On an
        endpoint with a `raster_api` the hrefs point into private storage, so
        the part of each file covering the AOI is downloaded through that API.

        Args:
            group: The products for one `(collection, date, half)`.
            item_key: The asset key as the endpoint publishes it.
            bbox: The AOI box in EPSG:4326.
            signer: The signer to read the collection's assets with.
            windows: Directory for the raster API's downloads. Only created on
                an endpoint that has one, and removed by the caller.

        Returns:
            Paths or URLs `merge_rasters` can open, in the group's order.

        Raises:
            ValueError: When no file in the group has pixels inside the AOI.
        """
        from pyramids.stac import resolved_href

        from earthlens.stac.raster_api import RasterApi
        from earthlens.stac.signers import alternate_preference_for

        endpoint = cast("Endpoint", self._endpoint_obj)
        if endpoint.raster_api is None:
            # Which `alternate-assets` mirror this signer must read instead of
            # the asset's canonical href. Requester-pays Landsat publishes a
            # canonical HTTPS href that 302s to the EROS login (unreadable with
            # an AWS key pair) alongside a readable `s3://` alternate; `None`
            # keeps the canonical href, and resolved_href falls back to it for
            # any asset that publishes no such alternate.
            alternate = alternate_preference_for(signer)
            # resolved_href resolves the asset href and applies the signer's
            # sign_href (SAS graft / CDSE /vsis3 rewrite / no-op for
            # requester-pays); _to_vsi then normalises a left-over s3:// to the
            # GDAL /vsis3/ path.
            sources = [
                _to_vsi(
                    resolved_href(
                        product.metadata["item"],
                        item_key,
                        signer=signer,
                        alternate=alternate,
                    )
                )
                for product in group
            ]
        else:
            collection = cast("Catalog", self._catalog).resolve(
                endpoint.key, group[0].metadata["collection_key"]
            )
            api = RasterApi(endpoint.raster_api)
            sources = [
                str(path)
                for n, product in enumerate(group)
                for path in api.fetch(
                    collection, product.id, item_key, bbox, windows / str(n)
                )
            ]
            if not sources:
                raise ValueError(
                    f"no pixels of {item_key!r} fall inside {bbox}: the matched "
                    f"item(s) {[product.id for product in group]} do not reach it."
                )
        return sources

    def _signer_for(self, collection_key: str) -> Any:
        """Return the signer to read `collection_key`'s assets with.

        A collection may override its endpoint's signer (catalog `signer:`
        field) — e.g. a requester-pays bucket on an otherwise-anonymous
        endpoint. Built signers are cached by type.

        Args:
            collection_key: The logical collection key.

        Returns:
            The endpoint signer, or the collection's override signer.
        """
        assert self._catalog is not None  # set in _initialize
        assert self._endpoint_obj is not None  # set in _initialize
        override = self._catalog.get_collection(collection_key).signer
        if not override or override == self._endpoint_obj.signer:
            return self._signer
        cached = self._signer_cache.get(override)
        if cached is None:
            from earthlens.stac.signers import build_signer

            cached = build_signer(override, **self._signer_credentials())
            self._signer_cache[override] = cached
        return cached

    def _signer_credentials(self) -> dict[str, Any]:
        """Assemble the non-`None` credential kwargs forwarded to `build_signer`.

        `build_signer` whitelists the kwargs each signer accepts, so the full
        set is safe to pass; `None` values are dropped so an unset `client_id`
        does not override the CDSE signer's default.

        Returns:
            A mapping of the set credential kwargs (`region`, `access_key`,
            `secret_key`, `username`, `password`, `token`, `client_id`).
        """
        assert self._endpoint_obj is not None  # set in _initialize
        creds = {
            "region": self._region or self._endpoint_obj.region,
            "access_key": self._access_key,
            "secret_key": self._secret_key,
            "username": self._username,
            "password": self._password,
            "token": self._token,
            "client_id": self._client_id,
        }
        return {key: value for key, value in creds.items() if value is not None}

    def _target_crs(self, group: list[RemoteProduct]) -> int | None:
        """Pick the mosaic target CRS for a date group, without opening rasters.

        Returns the user's `epsg` when set; otherwise, if the group's tiles
        report differing `proj:epsg` in their STAC metadata, the lowest of those
        (so `merge_rasters` reprojects them onto one grid); otherwise `None`
        (tiles share a CRS — `merge_rasters` keeps it). Reading the CRS from item
        metadata avoids opening every remote tile just to compare CRSs.

        Args:
            group: The products for one `(collection, date, half)`.

        Returns:
            An EPSG code to reproject to, or `None` to keep the native CRS.
        """
        if self._epsg:
            return self._epsg
        epsgs = {e for e in (_item_epsg(p.metadata["item"]) for p in group) if e}
        return sorted(epsgs)[0] if len(epsgs) > 1 else None

    def _nodata_for(self, collection_key: str, assets: list[str]) -> Any:
        """Pick the no-data marker for the mosaic/stack of a collection.

        Uses the catalog asset's `nodata` for the first requested asset that
        declares one. Otherwise returns pyramids' `INHERIT_NO_DATA`, so the
        mosaic takes the marker the source rasters themselves declare. A
        made-up `0` is wrong for a categorical band where `0` is a real class
        (WOfS `water`: `0` is dry land), because a crop over an area that is
        all `0` then finds no valid pixels. For a gap no source covers,
        pyramids picks a marker that fits the band's dtype.

        Args:
            collection_key: The logical collection key.
            assets: The requested asset keys, in priority order.

        Returns:
            The catalog `nodata`, or pyramids' `INHERIT_NO_DATA` sentinel.
        """
        from pyramids.dataset.merge import INHERIT_NO_DATA

        assert self._catalog is not None  # set in _initialize
        try:
            collection = self._catalog.get_collection(collection_key)
        except ValueError:
            return INHERIT_NO_DATA
        for band in assets:
            asset = collection.assets.get(band)
            if asset is not None and asset.nodata is not None:
                return asset.nodata
        return INHERIT_NO_DATA

    def _stack_bands(
        self, band_paths: list[Path], assets: list[str], nodata: Any
    ) -> Any:
        """Stack per-band mosaics into one multiband `Dataset`.

        Delegates to pyramids' `stack_bands(align=True, no_data_value=…)`: same
        -resolution bands stack directly, and mixed-resolution bands (e.g.
        Sentinel-2 `red` 10 m + `swir16` 20 m) are resampled onto the **first**
        requested band's grid. `no_data_value` is threaded through so the
        output carries the marker chosen for the collection.

        Args:
            band_paths: The single-band mosaics, in order.
            assets: One band name per path; the first path also defines the
                output grid for mixed-resolution stacks.
            nodata: The no-data marker: a catalog value, or the inherit
                sentinel from `_nodata_for`.

        Returns:
            A pyramids `Dataset` with one band per `band_paths` entry.
        """
        from pyramids.dataset.merge import stack_bands

        return stack_bands(
            [str(p) for p in band_paths],
            band_names=list(assets),
            align=True,
            no_data_value=nodata,
        )

    def download(
        self,
        progress_bar: bool = True,
        aggregate: AggregationConfig | None = None,
        errors: str = "warn",
    ) -> list[Path]:
        """Search, mosaic, and write one COG per `(collection, date)`.

        Args:
            progress_bar: Reserved for parity with the other backends.
            aggregate: Optional aggregation request. Accepted (not rejected)
                because `OUTPUT_KIND` is `"raster"`, so the facade forwards it.
                When set, the per-date COGs are reduced per time window into
                per-window COGs (see `_aggregate_cogs`) and the per-date
                intermediates are removed.
            errors: Partial-failure policy across the independent
                `(collection, date)` mosaics:

                * `"warn"` (default) — log each failed mosaic and return the
                  COGs of the mosaics that succeeded.
                * `"raise"` — propagate the first mosaic failure, for a
                  pipeline that must fail fast.
                * `"ignore"` — drop failed mosaics silently.

                A whole-endpoint failure — a rejected credential, a dead host
                — surfaces as an `AuthenticationError` re-raised under every
                policy (`fatal=`), never swallowed as an empty result.

        Returns:
            The written COG paths: one per `(collection, date)` when `aggregate`
            is `None`, or one per `(collection, window)` when `aggregate` is set.

        Raises:
            ValueError: When the search matched candidates on their bbox but the
                footprint screen dropped every one of them, so there are no
                pixels to write; or when the search stopped at the
                `max_candidates` budget before finding a covering item, which is
                reported separately because raising the budget is the remedy
                there and changing the request is the remedy in the other case. A
                search the API matched nothing for is not an error and still
                returns the empty list, and `search` / `count` / `preview` never
                raise for any of these.
        """
        self._errors = self.check_errors_policy(errors)
        paths = self._api_via_search_fetch()
        if not paths and self._budget_exhausted:
            where = ", ".join(f"{key} {bbox}" for key, bbox in self._budget_exhausted)
            raise ValueError(
                f"no item covering the AOI was found within the "
                f"{self._max_candidates}-candidate budget for {where}. The search "
                "stopped before the list ended, so a covering item may simply not "
                "have been reached: raise `max_candidates` to examine more, or "
                "narrow the AOI or date window so fewer candidates match."
            )
        if self._screened_out:
            raise ValueError(
                "every item the search matched was dropped because none covers "
                "the requested AOI: a STAC search filters on the item bbox, "
                "which for a footprint lying at an angle to the lon/lat grid is "
                "larger than the scene itself. Move the date window, or pick a "
                "collection whose footprints cover the AOI. The per-collection "
                "warnings name the bbox(es) concerned."
            )
        if aggregate is not None:
            return self._aggregate_cogs(aggregate)
        return paths

    def _aggregate_cogs(self, config: AggregationConfig) -> list[Path]:
        """Reduce the per-date COGs into per-`(window)` COGs via pyramids.

        Groups the COGs `_fetch` wrote by `(collection, antimeridian half)` —
        each group shares a grid — builds a `pyramids.dataset.DatasetCollection`
        over the group (time axis = acquisition date), labels each timestep with
        its `config.freq` window, and reduces with `config.op` via
        `DatasetCollection.groupby(labels).<op>()` (the COG analog of the
        NetCDF reducer CMEMS uses). One COG is written per `(group, window)`.

        Args:
            config: The aggregation request (`freq` window, `op` reducer,
                `out_dir`, `skipna`).

        Returns:
            The per-window COG paths.
        """
        from pyramids.dataset import Dataset, DatasetCollection, GeoReference
        from pyramids.dataset.cog import write_cog

        op = "mean" if config.op == "auto" else config.op
        out_dir = (
            Path(config.out_dir) if config.out_dir is not None else Path(self.root_dir)
        )
        out_dir.mkdir(parents=True, exist_ok=True)

        groups: dict[tuple[str, int], list[tuple[str, Path]]] = {}
        for collection_key, date, idx, path in self._written:
            groups.setdefault((collection_key, idx), []).append((date, path))

        written: list[Path] = []
        multi = len(self._aoi_bboxes) > 1
        for (collection_key, idx), dated in groups.items():
            dated.sort()
            dates = [d for d, _ in dated]
            files = [str(p) for _, p in dated]
            labels = window_labels(dates, config.freq)
            collection = DatasetCollection.from_files(files)
            reduced = getattr(collection.groupby(labels), op)(skipna=config.skipna)
            geo, epsg = _geo_of(Dataset, files[0])
            part = f"_part{idx}" if multi else ""
            # Flatten endpoint-namespaced keys ("eodc/gfm") so the "/" does not
            # target a non-existent subdirectory (matches _fetch's filenames).
            safe_key = safe_filename(collection_key)
            for label, array in reduced.items():
                target = out_dir / f"{safe_key}_{op}_{config.freq}_{label}{part}.tif"
                write_cog(
                    Dataset.from_array(
                        arr=array, geo_ref=GeoReference(geo=geo, epsg=epsg)
                    ),
                    str(target),
                )
                written.append(target)
        # The per-date COGs are intermediates of the aggregation; drop them so
        # the caller is left with only the per-window outputs.
        _cleanup([path for _, _, _, path in self._written])
        logger.info(
            f"STAC aggregate: {len(self._written)} COG(s) -> {len(written)} "
            f"window COG(s) (time/{config.freq} {op}) in {out_dir}"
        )
        return written


def _geo_of(dataset_cls: Any, path: str) -> tuple[Any, Any]:
    """Return `(geotransform, crs)` read from a written COG.

    Args:
        dataset_cls: The pyramids `Dataset` class.
        path: A COG path in the group (all share a grid).

    Returns:
        The geotransform and CRS to stamp on the per-window outputs. The CRS is
        its EPSG code, or WKT for a projection that has none.
    """
    ds = dataset_cls.read_file(path)
    return ds.geotransform, ds.epsg or ds.crs


def _item_epsg(item: Any) -> int | None:
    """Return a STAC item's `proj:epsg` from its properties, or `None`.

    Delegates to `pyramids.stac.read_extension_metadata`, which reads the
    item's `proj` extension (resolving `proj:code` / `proj:epsg`) the same way
    for a pystac `Item` or a raw STAC dict — so earthlens does not re-parse the
    projection extension itself.

    Args:
        item: A pystac `Item` or a raw STAC item dict.

    Returns:
        The integer EPSG code declared by the item, or `None` when absent.

    Examples:
        - Read the CRS from a raw STAC item dict:
            ```python
            >>> from earthlens.stac.backend import _item_epsg
            >>> _item_epsg({"properties": {"proj:epsg": 32631}, "assets": {}})
            32631

            ```
        - An item without `proj:epsg` yields `None`:
            ```python
            >>> from earthlens.stac.backend import _item_epsg
            >>> _item_epsg({"properties": {}, "assets": {}}) is None
            True

            ```
    """
    from pyramids.stac import read_extension_metadata

    return cast("int | None", read_extension_metadata(item, None).get("epsg"))


def _acq_date(item: Any) -> str:
    """Return a STAC item's acquisition date as `YYYY-MM-DD`.

    An item describing a period rather than an instant carries a null
    `datetime` and a `start_datetime` / `end_datetime` pair; the start dates it,
    so that two periods (NLDAS-3's months) never fall into one group.

    Args:
        item: A pystac `Item` (or a duck-typed stand-in with `datetime` /
            `properties["datetime"]`).

    Returns:
        The date portion of the item's datetime, else of its `start_datetime`,
        or `"unknown"` when it has neither.
    """
    dttm = getattr(item, "datetime", None)
    if dttm is not None and hasattr(dttm, "strftime"):
        return cast("str", dttm.strftime("%Y-%m-%d"))
    props = getattr(item, "properties", None)
    if props is None and isinstance(item, dict):
        props = item.get("properties")
    props = props or {}
    value = (
        props.get("datetime") or props.get("start_datetime")
        if isinstance(props, dict)
        else None
    )
    if isinstance(value, str) and len(value) >= 10:
        return value[:10]
    return "unknown"


def _covers_aoi(
    item: Any, aoi: Any, min_fraction: float = _MIN_OVERLAP_FRACTION
) -> bool:
    """Return whether `item`'s footprint covers enough of `aoi` to be read.

    Args:
        item: A STAC item; its `geometry` is the acquisition footprint.
        aoi: The AOI as a shapely geometry.
        min_fraction: Smallest share of the *smaller* of the footprint and `aoi`
            that their intersection may cover and still count. Defaults to
            `0.0001`; `0` keeps every item.

    Returns:
        True when the footprint covers at least `min_fraction` of whichever of the
        footprint and `aoi` is smaller. The keep cases, in the order they apply:

        - `min_fraction` of `0` keeps everything, which is the documented way to
          turn the screen off;
        - a geometry that is absent, empty or unparseable is kept, so a footprint
          we cannot judge never silently drops data that may well overlap;
        - a footprint whose longitudes fall outside `[-180, 180]` is shifted by
          360 degrees into range and then judged, so a `0`-`360`-convention
          footprint is neither lost nor exempted from the screen;
        - an invalid ring is repaired with `make_valid` and then judged;
        - a footprint with no area to take a fraction of — a Point or a
          LineString, or a degenerate AOI — is judged topologically, so one
          touching the AOI is kept and one away from it is not.

    Examples:
        - A footprint spanning the AOI covers it:
            ```python
            >>> from shapely.geometry import box
            >>> from earthlens.stac.backend import _covers_aoi
            >>> aoi = box(-4.0, 40.0, -3.0, 41.0)
            >>> scene = {"geometry": box(-4.5, 39.5, -2.5, 41.5).__geo_interface__}
            >>> _covers_aoi(scene, aoi)
            True

            ```
        - A footprint rotated 45 degrees can match the AOI on its bbox while
          covering none of it, which is what a STAC search cannot filter out:
            ```python
            >>> from shapely.geometry import Polygon, box
            >>> from earthlens.stac.backend import _covers_aoi
            >>> aoi = box(-4.0, 40.0, -3.0, 41.0)
            >>> diamond = Polygon(
            ...     [(-3.9, 42.0), (-2.0, 43.9), (-0.1, 42.0), (-2.0, 40.1)]
            ... )
            >>> round(box(*diamond.bounds).intersection(aoi).area / aoi.area, 2)
            0.81
            >>> _covers_aoi({"geometry": diamond.__geo_interface__}, aoi)
            False

            ```
        - An item publishing no footprint is kept, so nothing is dropped for a
          missing geometry:
            ```python
            >>> from shapely.geometry import box
            >>> from earthlens.stac.backend import _covers_aoi
            >>> _covers_aoi({"id": "no-geometry"}, box(-4.0, 40.0, -3.0, 41.0))
            True

            ```

    See Also:
        STAC._search: Applies this screen before `max_items` caps the results.
    """
    geometry = getattr(item, "geometry", None)
    if geometry is None and isinstance(item, dict):
        geometry = item.get("geometry")
    result = True
    # A zero floor is the documented off-switch, so it must short-circuit the
    # whole screen rather than every individual rule below -- the zero-area rule
    # ignores `min_fraction` entirely, which used to leave the off-switch working
    # for polygons and silently failing for Point and LineString footprints.
    if geometry and min_fraction > 0:
        # The parse and the overlay are both inside the guard. An unknown `type`
        # raises ShapelyError (GeometryTypeError) and a missing `coordinates`
        # raises KeyError at parse time, but a self-intersecting or non-noded ring
        # -- common in real catalogs -- parses fine and raises GEOSException
        # (also a ShapelyError) from `intersection`, which is the step most likely
        # to throw. Neither should cost us a usable scene.
        try:
            footprint = shape(geometry)
            if not footprint.is_valid:
                # Repair before measuring, not only after a raise: a symmetric
                # self-intersecting ring has an `area` that cancels to 0, so it
                # would otherwise reach the zero-scale rule below and be kept
                # without ever being judged.
                footprint = make_valid(footprint)
            result = _overlaps(_normalise_longitudes(footprint), aoi, min_fraction)
        except (AttributeError, KeyError, TypeError, ValueError, ShapelyError):
            result = True
    return result


def _normalise_longitudes(footprint: Any) -> Any:
    """Shift a footprint whose longitudes leave `[-180, 180]` back into range.

    Some providers publish a `0`-`360` longitude, emitting `181.5` where RFC 7946
    wants `-178.5`. The AOI bboxes are always normalised, so such a footprint
    intersects none of them and would be dropped wherever it really is. Shifting
    it by a whole turn puts it back on the same meridian as the AOI, after which
    the ordinary measurement applies — which matters because exempting these
    footprints from the screen instead would keep a Pacific scene for a European
    AOI, let it consume the item cap and have it fetched for nothing.

    Args:
        footprint: The item's footprint as a shapely geometry.

    Returns:
        The footprint shifted by -360, +360 or not at all, whichever brings its
        longitudes inside `[-180, 180]`. A footprint already in range, one with
        no bounds to read (an empty geometry's are `nan`), or one too wide for any
        shift to help is returned unchanged.
    """
    min_x, _, max_x, _ = footprint.bounds
    shift = 0.0
    if min_x >= 180.0:
        shift = -360.0
    elif max_x <= -180.0:
        shift = 360.0
    return translate(footprint, xoff=shift) if shift else footprint


def _overlaps(footprint: Any, aoi: Any, min_fraction: float) -> bool:
    """Return whether `footprint` shares enough area with `aoi` to be worth reading.

    Args:
        footprint: The item's footprint as a shapely geometry.
        aoi: The AOI as a shapely geometry.
        min_fraction: Smallest share of the smaller geometry the intersection may
            cover and still count.

    Returns:
        True when the intersection covers at least `min_fraction` of whichever of
        the two geometries is smaller, or when the footprint is empty (which
        cannot be judged, so it is kept).
    """
    result = True
    if not footprint.is_empty:
        # Scale by the smaller geometry so the measure does not invert for an AOI
        # larger than one scene; see `_MIN_OVERLAP_FRACTION`.
        scale = min(aoi.area, footprint.area)
        if scale <= 0.0:
            # A Point or LineString footprint -- or a degenerate AOI -- has no
            # area to take a fraction of, so judge it topologically instead of
            # letting a zero floor keep everything, however far away it is.
            result = footprint.intersects(aoi)
        else:
            result = footprint.intersection(aoi).area >= min_fraction * scale
    return result


def _to_vsi(href: str) -> str:
    """Rewrite an `s3://bucket/key` href to the GDAL `/vsis3/bucket/key` path.

    GDAL cannot open an `s3://` URL directly. Signers that only set the GDAL env
    (e.g. the requester-pays signer) leave the href as `s3://`, so normalise it
    here so the asset is actually readable. Non-`s3://` hrefs are returned
    unchanged (an already-`/vsis3/`-rewritten CDSE href is left as-is).

    Args:
        href: A (possibly already signed) asset href.

    Returns:
        The GDAL-readable href.
    """
    if href.startswith("s3://"):
        return "/vsis3/" + href[len("s3://") :]
    return href


def _one_file_per_band(name: str, path: Path) -> list[tuple[str, Path]]:
    """Return a mosaic as named single-band files, the shape `stack_bands` takes.

    An asset usually holds one band, and its mosaic is returned as it is. One
    that holds several (a colour picture) is written out as a file per band.

    Args:
        name: The asset key.
        path: The asset's mosaic. Deleted once it has been split.

    Returns:
        `(band name, file)` pairs: the asset key itself for a single band, else
        the key suffixed `_1`, `_2`, ….
    """
    from pyramids.dataset import Dataset, GeoReference

    mosaic = Dataset.read_file(str(path))
    bands = mosaic.shape[0]
    files = [(name, path)]
    if bands > 1:
        geo_ref = GeoReference(geo=mosaic.geotransform, epsg=mosaic.crs)
        files = []
        for n in range(bands):
            file = path.with_name(f"{path.stem}_{n + 1}.tif")
            written = Dataset.from_array(
                mosaic.io.read_array(band=n),
                geo_ref=geo_ref,
                no_data_value=mosaic.no_data_value[n],
                path=file,
            )
            close_quietly(written)
            files.append((f"{name}_{n + 1}", file))
    close_quietly(mosaic)
    if bands > 1:
        _cleanup([path])
    return files


def _describe_group(
    item: tuple[tuple[str, str, tuple], list[RemoteProduct]],
) -> str:
    """Render one `(collection, date, bbox)` group for the `_run_items` log.

    Args:
        item: One `((collection_key, date, bbox_key), group)` pair from
            `_group_products`.

    Returns:
        str: The collection key and date, quoted.
    """
    (collection_key, date, _bbox_key), _group = item
    return repr(f"{collection_key} {date}")


def _group_products(
    products: list[RemoteProduct],
) -> list[tuple[tuple[str, str, tuple], list[RemoteProduct]]]:
    """Group products by `(collection_key, date, source bbox)`, first-seen order.

    The source bbox is part of the key so an antimeridian-crossing request —
    whose two halves are searched separately — produces one mosaic per half
    rather than collapsing both sides into a single (un-croppable) group.

    Args:
        products: The list returned by `_search`.

    Returns:
        `[((collection_key, date, bbox), [products...]), ...]`.
    """
    groups: dict[tuple[str, str, tuple], list[RemoteProduct]] = {}
    for product in products:
        key = (
            product.metadata["collection_key"],
            product.metadata["date"],
            product.metadata["bbox"],
        )
        groups.setdefault(key, []).append(product)
    return list(groups.items())


def _cleanup(paths: list[Path]) -> None:
    """Best-effort removal of the per-band temporary mosaics.

    Args:
        paths: Temporary band-mosaic paths to delete.
    """
    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass
