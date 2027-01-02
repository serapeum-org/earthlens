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

Check the login before the first download, not after it fails.

## Rules

- **Never ask for a key, token or password in the chat. Never print or open a credential file or variable.** Point the
  user to the setup page and wait, and only check that a login exists. Copy one to another variable only when the user
  asks for that, and never show its value.
- Only the user can create an account, a key, or accept a licence. Do not do it for them.
- Never put a credential in a command, in `--option`, or in a script you write. earthlens reads them itself.
- If a login is missing, say so, link the setup page, and offer a dataset that needs no login if one fits.

## 1. Check

Name the source. Some sources need a login only for some of their datasets, so add the dataset if you know it. Write
`python` where `python3` does not exist:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_request.py" ecmwf
```

It never reads a value. `login` in the result says:

- `needed`: `false`, `true`, or for which datasets only.
- `found`: whether a login exists. `null` means that this source has several ways to log in, which it cannot check.
- `where`: the file or the variables that hold the login. Any one of them is enough.
- `setup`: the page that explains it. `note`: what else the user has to know.

If you cannot run commands, most sources need no login. These do: `ecmwf`, `gee`, `cmems`, `earthdata`, `asf`,
`eumetsat`, `firms`, `openaq`, `airnow`, `nrel`, `wdpa`, `iucn`, `openeo`, `sentinel_hub` and `mswep`.

## 2. Explain

**ECMWF Climate Data Store (`ecmwf`):** a free account, and a file named `.cdsapirc` in the home folder. Setup:
[CDS credentials](https://serapeum-org.github.io/earthlens/latest/examples/authentication/). The user must also accept
each dataset's licence once, on that dataset's own page. Most are on the CDS site, but some are on its sister sites,
such as the Atmosphere Data Store. A missing licence only shows up when the download starts, and the error names the
page.

**Google Earth Engine (`gee`):** a Google Cloud project registered for Earth Engine, and a service account with a JSON
key file. `GEE_SERVICE_ACCOUNT` is the email of the service account and `GEE_SERVICE_KEY` the path to the key file.
`GEE_PROJECT` is only needed when the project is not the one named in the key file. Setup:
[service account guide](https://serapeum-org.github.io/earthlens/latest/reference/gee/service-account-setup/). It has
several steps, and registration can take a day or two. If the user is in a hurry, look for the same data elsewhere.

**Any other source:** link the page in `setup`. For `openeo`, `sentinel_hub` and `mswep`, read that page before you
advise the user.

## 3. After the user set it up

Check again. A variable set in another terminal does not reach this session: if it is still missing, ask the user to set
it permanently and restart Claude Code. A new file works straight away.

## Messages about a login or a licence

| Message | Meaning | What to do |
|---|---|---|
| `AuthenticationError` | The login is missing, wrong or expired | Check it as in step 1 |
| `cdsapi could not authenticate` | `.cdsapirc` is missing or wrong | Send the user to the CDS setup page |
| `PermissionError` from `ecmwf` | The dataset's licence is not accepted | Give the user the link in the message. Only they can accept it |
| `is not registered to use Earth Engine` | The Google Cloud project is not registered | Send the user to the Earth Engine guide |
| HTTP 403 from `eumetsat` | The product's licence is not accepted | The user accepts it in the EUMETSAT portal |
