---
name: set-up-login
description: Check and set up the login that a data source of earthlens needs, such as ERA5 from the Climate Data Store, Google Earth Engine, NASA Earthdata or Copernicus Marine. Use when the user asks how to get or set up such an account or key, when a login is missing, or when a download fails because of a login or a licence that is not accepted.
allowed-tools: Bash(earthlens datasets search *), Bash(earthlens datasets show *)
hooks:
  PreToolUse:
    - matcher: Bash|PowerShell|Read
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
  PostToolUse:
    - matcher: Bash|PowerShell
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
  PostToolUseFailure:
    - matcher: Bash|PowerShell
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
---

# Set up a login for a data source

Check the login before the first download, not after it fails. Find the source below, check whether its login exists,
and if not, explain the setup and link its page.

## Rules

- **Never ask for a key, token or password in the chat. Never print or open a credential file or variable.** Point the
  user to the setup page and wait, and only check that a login exists. Copy one to another variable only when the user
  asks for that, and never show its value.
- Only the user can create an account, a key, or accept a licence. Do not do it for them.
- Never put a credential in a command, in `--option`, or in a script you write. earthlens reads them itself.
- If a login is missing, say so, link the setup page, and offer a dataset that needs no login if one fits.

Some sources need a login only for some of their datasets. The "Login" column in the guides of the `find-dataset` skill
says which.

## No login needed

`chc`, `s3`, `dem`, `fabdem`, `bathymetry`, `soilgrids`, `ghsl`, `worldpop`, `nwp`, `nwm`, `goes`, `cmip6`, `erddap`,
`argo`, `usgs_water`, `osm`, `overture`, `admin`, `gdacs` and most others. Each provider's row in the
[provider list](https://serapeum-org.github.io/earthlens/latest/reference/providers/) says what it needs.

`stac` depends on the endpoint: `earth-search` datasets are open, and `cdse` ones need an account.

## ECMWF Climate Data Store (`ecmwf`)

Needs a free account and a file named `.cdsapirc` in the home folder, or the variables `CDSAPI_URL` and `CDSAPI_KEY`.

Check that it exists, without reading it:

```bash
test -f ~/.cdsapirc && echo found
```

```powershell
Test-Path "$HOME/.cdsapirc"
```

Setup: [CDS credentials](https://serapeum-org.github.io/earthlens/latest/examples/authentication/)

**The user must also accept each dataset's licence once**, on that dataset's own page. Most are on the CDS site, but
some are on its sister sites, such as the Atmosphere Data Store. The error message names the page. A missing licence
only shows up when the download starts, and only the user can accept it.

## Google Earth Engine (`gee`)

Needs a Google Cloud project registered for Earth Engine, and a service account with a JSON key file. Set:

- `GEE_SERVICE_ACCOUNT`: the service account's email
- `GEE_SERVICE_KEY`: the path to the key file
- `GEE_PROJECT`: only when the project is not the one named in the key file

Check that they are set, without showing them:

```bash
[ -n "$GEE_SERVICE_ACCOUNT" ] && [ -n "$GEE_SERVICE_KEY" ] && echo set
```

```powershell
[bool]$env:GEE_SERVICE_ACCOUNT -and [bool]$env:GEE_SERVICE_KEY
```

Setup: [service account guide](https://serapeum-org.github.io/earthlens/latest/reference/gee/service-account-setup/).
It has several steps, and registration can take a day or two. If the user is in a hurry, look for the same data
elsewhere first.

## Other providers

Many of these also accept a login saved in a file. Check for the file before you say that a login is missing, but do not
open it.

| Source | Variables | Saved login | Setup page |
|---|---|---|---|
| `earthdata` | `EARTHDATA_TOKEN`, or `EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD` | `~/.netrc` | [Earthdata][earthdata] |
| `emdat`, only for `gdis:` | The same as `earthdata` | `~/.netrc` | [Earthdata][earthdata] |
| `asf` | The same as `earthdata` | `~/.netrc` | [ASF][asf] |
| `cmems` | `COPERNICUSMARINE_SERVICE_USERNAME` and `COPERNICUSMARINE_SERVICE_PASSWORD` | `~/.copernicusmarine/.copernicusmarine-credentials` | [CMEMS][cmems] |
| `eumetsat` | `EUMETSAT_CONSUMER_KEY` and `EUMETSAT_CONSUMER_SECRET` | `~/.eumdac/credentials` | [EUMETSAT][eumetsat] |
| `firms` | `FIRMS_MAP_KEY` | none | [FIRMS][firms] |
| `openaq` | `OPENAQ_API_KEY` | none | [OpenAQ][openaq] |
| `airnow` | `AIRNOW_API_KEY` | none | [AirNow][airnow] |
| `nrel` | `NREL_API_KEY` and `NREL_EMAIL` | none | [NREL][nrel] |
| `wdpa` | `WDPA_TOKEN` | none | [WDPA][wdpa] |
| `iucn` | `IUCN_TOKEN` | none | [IUCN][iucn] |
| `gfw` | `GFW_API_KEY` | none | [Risk indicators][risk] |

A `~/.netrc` file only counts if it has an entry for `urs.earthdata.nasa.gov`. If you cannot tell, ask the user.

For radar data that comes through `earthdata`, such as OPERA, a token alone does not work. Use the user name and
password there, or take the data from `asf`.

`openeo`, `sentinel_hub` and `mswep` also need an account, and each has more than one way to log in. Read the provider's
own page before you advise the user. The same goes for `himawari-ahi-fldk` of `jaxa`. Its other datasets in the guides
are open.

## Messages about a login or a licence

| Message | Meaning | What to do |
|---|---|---|
| `AuthenticationError` | The login is missing, wrong or expired | Find the source above |
| `cdsapi could not authenticate` | `.cdsapirc` is missing or wrong | Send the user to the CDS setup page |
| `PermissionError` from `ecmwf` | The dataset's licence is not accepted | Give the user the link in the message. Only they can accept it |
| `is not registered to use Earth Engine` | The Google Cloud project is not registered | Send the user to the Earth Engine guide |
| HTTP 403 from `eumetsat` | The product's licence is not accepted | The user accepts it in the EUMETSAT portal |

## After the user sets a credential

A variable set in another terminal does not reach this session. If a check still fails, ask the user to set it
permanently and restart Claude Code. A new `.cdsapirc` file works straight away.

[earthdata]: https://serapeum-org.github.io/earthlens/latest/reference/earthdata/introduction/
[asf]: https://serapeum-org.github.io/earthlens/latest/reference/asf/introduction/
[cmems]: https://serapeum-org.github.io/earthlens/latest/reference/cmems/introduction/
[eumetsat]: https://serapeum-org.github.io/earthlens/latest/reference/eumetsat/introduction/
[firms]: https://serapeum-org.github.io/earthlens/latest/reference/firms/introduction/
[openaq]: https://serapeum-org.github.io/earthlens/latest/reference/openaq/introduction/
[airnow]: https://serapeum-org.github.io/earthlens/latest/reference/airnow/introduction/
[nrel]: https://serapeum-org.github.io/earthlens/latest/reference/nrel/introduction/
[wdpa]: https://serapeum-org.github.io/earthlens/latest/reference/wdpa/introduction/
[iucn]: https://serapeum-org.github.io/earthlens/latest/reference/iucn/introduction/
[risk]: https://serapeum-org.github.io/earthlens/latest/reference/risk_indicators/introduction/
