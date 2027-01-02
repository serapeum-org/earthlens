# Testing rules

Ten rules a reviewer can apply without reading the audit they came from. Each one exists because the suite
broke that way at least once; the enforcement column says what catches a violation now, so none of them
depends on someone remembering.

| # | Rule | Enforced by |
|---|------|-------------|
| `R1` | A live test **never skips** for an outage or a missing key. A server problem goes through `@pytest.mark.requires_host(...)`, `raise_upstream` or `raise_unavailable`; a key goes through `@pytest.mark.requires_credentials(...)` | `TestLiveProblemsAreNamedNotSkipped` |
| `R2` | **No network at module scope** in a test file. A probe goes behind `requires_host` or an autouse fixture | `TestNoImportTimeNetworkProbes` + `--disable-socket` |
| `R3` | A non-`e2e` test may not open a socket. Fake the transport, replay a cassette, use an emulator on loopback, or mark it `e2e` | `--disable-socket --allow-unix-socket --allow-hosts=127.0.0.1,::1` |
| `R4` | A missing optional SDK is a **skip** (`pytest.importorskip`) or irrelevant (a `sys.modules` fake) — never a collection error | `TestOptionalSdkAbsenceIsASkip` |
| `R5` | Every marker is declared **once**, in `earthlens.testing._markers`, and changes what runs. A marker nothing selects on gets deleted | `--strict-markers` |
| `R6` | A backend's selector marker comes from the directory auto-tagger, not a hand-written `pytestmark` | `tag_items_by_directory` |
| `R7` | A cross-backend contract is a `Base*` class in `earthlens.testing`, subclassed by the provider. **Core's tests never import a provider** | `TestCoreTestsDoNotDependOnProviders` |
| `R8` | A new JSON-REST backend gets a cassette, not a new `FakeResponse` class; a new bucket backend gets the `s3_emulator` | `TestBucketTestsUseTheEmulator` (buckets); review (REST) |
| `R9` | Every e2e CI lane carries `--junitxml` + `assert_tests_ran.py`, `-rs`, a `--timeout` per test, a `timeout-minutes` and a path scope. An exemption is declared in the lane table | the lane table in `tests-e2e-reusable.yml` |
| `R10` | A chronically unreliable live backend goes to `quarantined` — not deleted, and not left reddening a shared lane | review |

## Why each one

**`R1` — `SKIPPED` hides the reason.** A server that is down, a server that blocks us and a key nobody configured
need three different reactions, and a skip shows none of them. So a live test gets the result that names its
problem:

| Result | Raised as | Effect on the lane |
|---|---|---|
| `UNAVAILABLE` | `UpstreamUnavailableError` | a warning |
| `BLOCKED` | `UpstreamBlockedError` | a warning |
| `NO CREDENTIALS` | `MissingCredentialsError` | red, unless the backend is declared in `assert_tests_ran.py` with a reason |
| `FAILED` | anything else | red |

`UpstreamError` is the parent of the first two. Errors of other libraries cannot inherit from it, so
`classify_upstream` decides which of the two they amount to. A `403` counts as a block only for a service that takes
no key (`raise_public_endpoint`); with a key it can be a permission problem of ours, so it fails.

A result alone does not say whose fault it is: a `404` can be an outage, and a `500` can be our own wrong request. So
CI runs a test that did not pass again on the last commit of `main` where it passed (`live_recheck.py`):

| Current commit | Last good commit | Cause | Effect |
|---|---|---|---|
| does not pass | does not pass | the server | a warning, with the number of days it has lasted |
| does not pass twice | passes | our change | red, also when the first result was `UNAVAILABLE` |
| passes the second time | passes | a short problem of the server | a warning |
| fails | none known | not comparable | red |

A failure that only we can repair is not compared, because the old commit fails on it too: a rejected key, a licence
nobody accepted, or a scene of the provider that a test names and that is gone (`@pytest.mark.own_test_data`). It stays
red.

**`R2` — `-m` deselects after collection.** Collection imports every module, so a probe at module scope runs in
the unit lane too. Decorator expressions count: `@pytest.mark.skipif(not _probe(), ...)` is evaluated at
import.

**`R3` — measured caveat.** `pytest-socket` installs its block *per test*, so it does not see a socket opened
during collection. The flag is the regression net behind `R2`, not a substitute for it.

**`R4` — `extras: all` hides this.** Every CI lane installs every SDK, so "the extra is missing" is a state the
matrix cannot reach — but it is the state every `pip install earthlens` starts in. The `no-extras` lane exists
to run that case.

**`R5` — a warning is not an error.** An undeclared marker degrades to `PytestUnknownMarkWarning`, and a marker
that warns selects nothing. In a lane keyed on `-m "e2e and <backend>"`, that is a silently empty run.

**`R7` — core is released on its own.** A core test that imports a provider has an undeclared dependency on a
separately versioned distribution. The `Base*` classes let the provider assert the contract from its own lane,
where the failure is attributed correctly.

**`R8` — the tier exists, and the bucket half is enforced.** `earthlens.testing` ships `s3_emulator` (an
in-process S3) and `vcr_config` (cassettes, record mode `none`, credentials filtered). All six bucket backends
— goes, nwm, nwp, dem, radar, s3 — now run against the emulator, and `TestBucketTestsUseTheEmulator` fails any
new class that re-implements the S3 listing contract. Four cases are allow-listed, each because a real bucket
cannot express them: two drive a second page of pagination (the emulator paginates only past a thousand keys),
one asserts what the SDK was *called with*, and one injects a mid-transfer failure.

Ten REST backends now carry a cassette too — climate_indices, drought, pvgis, gdacs, bathymetry, nsi,
hanze, nrel, iucn and risk_indicators — recorded live and replayed with the socket blocked *and* the
environment stripped of credentials, so a cassette that only worked because a key happened to be exported
would fail. `test_cassette_hygiene.py` re-checks every committed recording for an unscrubbed header or query
parameter, so the scrubbing is a gate rather than a habit.

Recording one is `--record-mode=once` with the network open; `vcr_config` reads that flag rather than pinning
`record_mode`, because `use_cassette` lets the fixture override the command line and a hardcoded `none` would
make recording impossible.

obis cannot join at all: `pyobis` fetches through `requests_cache`, which reaches for `_request_url` on the
raw response and so raises `AttributeError` against vcrpy's `VCRHTTPResponse`. An SDK that wraps its own
transport is outside what a cassette can record.

Four more backends are deliberately left on fakes: glaciers, ghsl, worldpop and cmems fetch the payload itself, so
their cassettes came out at 58 MB, 8 MB, 2.3 MB and 2.1 MB. A cassette stores the response body, and committing
a raster to git to avoid downloading it is a bad trade. If those need the tier, they need a metadata-only call
to record against.

## The three test tiers

| Tier | What it is | How to write one |
|------|-----------|------------------|
| 1. no network | the default. Fakes on the `requests` seam | `fake_http` / `FakeResponse` from `earthlens.testing` |
| 2. offline, real wire | a recorded exchange or an in-process service | `@pytest.mark.vcr` (cassette) or the `s3_emulator` fixture |
| 3. live | the real provider, credentials and all | `@pytest.mark.e2e` plus `@pytest.mark.requires_host(...)` / `requires_credentials(...)` |

Tier 2 is the one to reach for when a hand-written double would have to guess at the provider's behaviour —
the error body, the pagination envelope, the exact `ClientError` code. Those guesses are where the doubles
drifted from reality.
