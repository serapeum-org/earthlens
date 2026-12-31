"""Shared pytest fixtures, hooks and markers for earthlens and its backends.

Imported by each member distribution's `tests/conftest.py`. It lives in the
installed package rather than in a test directory because pytest's rootdir
becomes the *member* directory when a member is run on its own — which is how CI
runs them — so a repo-root `conftest.py` silently would not load and a module
under `libs/core/tests/` would not be importable. An installed module is
reachable from any rootdir.

The `numpy.testing` / `pandas.testing` precedent: shipping test support beside
the code it tests, so downstream code testing its own backend gets the same
seams rather than reinventing them.

What lives here, by submodule:

| Submodule | Surface                                                    |
|-----------|------------------------------------------------------------|
| `_http`   | the transport seam (`unpooled_http_transport`)             |
| `_live`   | the live-test results: unavailable, blocked, no credentials |
| `_dirs`   | per-test output/cache isolation                            |
| `_markers`| the one marker registry, registered via `pytest_configure` |
| `_tagging`| the directory-derived backend marker for every test       |
| `_fakes`  | the shared `requests.Response` double and the URL router  |
| `_contracts` | the cross-backend contracts and their `Base*` classes  |
| `_aws`    | an in-process S3 (moto), so a bucket backend meets real semantics |
| `_cassettes` | recorded provider exchanges, replayed with no socket     |

Requires pytest, which is why it is behind the `test` extra
(`pip install earthlens-core[test]`) — importing this module without it raises
`ImportError`. Nothing in the runtime package imports it.
"""

from __future__ import annotations

from earthlens.testing._aws import aws_credentials, s3_emulator, seed_s3
from earthlens.testing._cassettes import assert_cassette_is_scrubbed, vcr_config
from earthlens.testing._contracts import (
    EQUIVALENT_DATE_FORMS,
    BaseBackendDateContract,
    BaseCatalogContract,
    BaseOutputKindContract,
    BasePolygonAoiContract,
    assert_capability_flags_are_bools,
    assert_catalog_loader_shape,
    assert_equivalent_date_forms_agree,
    assert_iso_datetime_string_accepted,
    assert_no_raw_date_parsing,
    assert_output_kind_is_declared,
    assert_polygon_support_matches,
)
from earthlens.testing._dirs import _earthlens_dirs_scratch, isolate_earthlens_dirs
from earthlens.testing._fakes import FakeHttp, FakeResponse, fake_http
from earthlens.testing._http import real_pooled_session, unpooled_http_transport
from earthlens.testing._live import (
    classify_upstream,
    pytest_collection_modifyitems,
    pytest_report_teststatus,
    pytest_runtest_call,
    pytest_runtest_makereport,
    pytest_runtest_setup,
    pytest_sessionfinish,
    pytest_terminal_summary,
    raise_public_endpoint,
    raise_unavailable,
    raise_upstream,
    require_marked_hosts,
    require_reachable,
    reset_reachability_cache,
)
from earthlens.testing._markers import MARKERS, pytest_configure
from earthlens.testing._tagging import marker_for_path, tag_items_by_directory

__all__ = [
    "EQUIVALENT_DATE_FORMS",
    "MARKERS",
    "BaseBackendDateContract",
    "BaseCatalogContract",
    "BaseOutputKindContract",
    "BasePolygonAoiContract",
    "FakeHttp",
    "FakeResponse",
    "_earthlens_dirs_scratch",
    "assert_cassette_is_scrubbed",
    "assert_capability_flags_are_bools",
    "assert_catalog_loader_shape",
    "assert_equivalent_date_forms_agree",
    "assert_iso_datetime_string_accepted",
    "assert_no_raw_date_parsing",
    "assert_output_kind_is_declared",
    "assert_polygon_support_matches",
    "aws_credentials",
    "classify_upstream",
    "fake_http",
    "isolate_earthlens_dirs",
    "marker_for_path",
    "pytest_collection_modifyitems",
    "pytest_configure",
    "pytest_report_teststatus",
    "pytest_runtest_call",
    "pytest_runtest_makereport",
    "pytest_runtest_setup",
    "pytest_sessionfinish",
    "pytest_terminal_summary",
    "raise_public_endpoint",
    "raise_unavailable",
    "raise_upstream",
    "real_pooled_session",
    "require_marked_hosts",
    "require_reachable",
    "reset_reachability_cache",
    "s3_emulator",
    "seed_s3",
    "tag_items_by_directory",
    "unpooled_http_transport",
    "vcr_config",
]
