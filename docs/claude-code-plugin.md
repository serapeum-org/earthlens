# Claude Code plugin

The earthlens plugin for [Claude Code](https://code.claude.com/docs) lets you ask for data in plain words. You give an
area, a time range and a description of the data. Claude finds the dataset, checks what it needs, downloads it with
earthlens, and checks the files.

!!! note "Needs a release after 0.36.0"
    The plugin is not part of earthlens 0.36.0 or older, so the commands below only work with a later release.

## What you need

- Claude Code
- Python 3.11.5 or newer. If earthlens is missing or older than the plugin, Claude offers to install or upgrade it in
  your project's environment
- An account with the data provider, for the providers that need one. Many need none

## Install

Run these two commands in Claude Code:

```
/plugin marketplace add serapeum-org/marketplace
/plugin install earthlens@serapeum
```

Then run `/reload-plugins`, or start a new session.

## Try it without installing

Get the repository at the version of earthlens that you have installed. `pip show earthlens` prints it. If it prints
nothing, install earthlens first. Then start Claude Code in your own project folder:

```bash
git clone --depth 1 --branch VERSION https://github.com/serapeum-org/earthlens.git
claude --plugin-dir path/to/earthlens/plugin
```

Replace `VERSION` with that number, so that the plugin matches your earthlens. The plugin is loaded for that session
only, and nothing is installed.

## Your first request

Start with CHIRPS rainfall, because it needs no account. Put a location file in the folder, such as a GeoJSON or a
shapefile, and ask:

> Get me daily CHIRPS rainfall for basin.geojson, 1 to 2 June 2022.

Claude tells you the area it read from the file, downloads one file per day, and reports the range of values. It also
saves a short Python script, so that you can repeat the download without Claude.

You can be less exact. These also work:

> I need rainfall data for basin.geojson, June 2022.

> Get me the Copernicus 90 m elevation data for basin.geojson.

> Get me the earthquakes of magnitude 5 or more in the box 135,30,146,42 for January 2024.

For the first one, Claude offers you a choice of datasets.

## Other things you can ask

You do not have to start with a download:

> Which rainfall datasets are there for Kenya?

> Set up my login for ERA5.

> What is in data.nc, and are the values plausible?

Claude picks the skill for your request. You can also start one yourself:

| Skill | What it does |
|---|---|
| `/earthlens:download-data` | Downloads data, checks it, and saves a script |
| `/earthlens:install-earthlens` | Finds, installs or upgrades earthlens |
| `/earthlens:find-dataset` | Finds and compares datasets |
| `/earthlens:set-up-login` | Checks a login, and explains how to set it up |
| `/earthlens:check-files` | Says what is in a file, and whether it is complete and plausible |
| `/earthlens:summarise-data` | Makes daily, monthly, seasonal or yearly values |
| `/earthlens:use-in-python` | Writes Python code with earthlens, for a script, notebook or program |

## Monthly and yearly values

Claude can also turn files with many time steps into daily, monthly, seasonal or yearly values:

> Make monthly totals from the CHIRPS files in data/chirps.

It writes one GeoTIFF per period. It also tells you which periods are not complete, for example when your files end in
the middle of a month. The skill for this is `/earthlens:summarise-data`.

## When Claude asks first

- **The request is not complete**, for example a single point with no size for the area.
- **Several datasets fit.** Claude shows the differences and says which one it would pick.
- **The download is large**, over about 1 GB to transfer or on disk.
- **A login is missing.** Claude links the setup page and waits.

Before a download above 1 GB, Claude Code itself asks you as well, whatever Claude decided.

## What the plugin refuses

Once Claude uses one of the skills, the plugin checks each command before it runs. It refuses a command that shows a
login, installs into the Python of your system, prints a whole catalog, downloads something that was not checked, or
has failed twice already. Claude then gets a short message that says what to do instead. In a session that does not use
earthlens, nothing is checked.

## Python code

For a script, a notebook or your own program, ask for code:

> Write a Python script that gives me the mean daily rainfall of the polygon in basin.geojson from Google Earth Engine.

## Logins

Set up a login yourself, by following the provider's page. The [Climate Data Store](examples/authentication.md) and
[Google Earth Engine](reference/gee/service-account-setup.md) are the most common ones.

**Never paste a key, token or password into the chat.** Claude is told not to ask for one, and the plugin refuses
commands that open your credential files. earthlens reads them itself.

## Check the result

Claude can choose a dataset that does not fit your purpose. Before you use the data, check the dataset, the unit and the
period in its report. Two things often surprise people:

- A normal ERA5 download holds 00:00, 06:00, 12:00 and 18:00 UTC, not every hour. Do not add up its rainfall.
- Some sources cut the data to your polygon, others to its bounding box, and a few give whole tiles, such as the
  elevation data above. The report says which.

## Update

Run these two commands in a terminal, then `/reload-plugins` in Claude Code:

```bash
claude plugin marketplace update serapeum
claude plugin update earthlens@serapeum
```

Claude Code can also do this for you, but it is off by default for this marketplace. To turn it on, run `/plugin`, go to
the **Marketplaces** tab, select `serapeum` and turn auto-update on.

A plugin loaded with `--plugin-dir` is read from your copy of the repository. After you upgrade earthlens, get a new
copy at the new version.

Keep earthlens up to date as well. The plugin has the same version number as the earthlens release it was written for.

## For maintainers

The release of the plugin and its test requests on GitHub need two tokens, `MARKETPLACE_TOKEN` and
`CLAUDE_CODE_OAUTH_TOKEN`. The
[README of the plugin](https://github.com/serapeum-org/earthlens/blob/main/plugin/README.md#secrets) lists their scopes,
and how to create and renew them.

## Problems

If a download fails, see [Troubleshooting](troubleshooting.md). For a wrong answer from the plugin itself,
[open an issue](https://github.com/serapeum-org/earthlens/issues) with your request and Claude's reply.
