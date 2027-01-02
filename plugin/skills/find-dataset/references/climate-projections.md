# Climate projections

| Source and dataset | What it is | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `isimip` `pr` | 5 models, corrected with observations | 0.5° | daily | up to 2100 | no |
| `cmip6` `tas` | All models (CMIP6), as they are | about 1° to 3° | monthly, daily | 1850 to 2100 | no |
| `gee` `NASA/GDDP-CMIP6` | CMIP6, corrected and on a finer grid | 0.25° | daily | from 1950 | Earth Engine |

- **Which one:** `isimip` or `gee` as input for another model, such as for floods or crops. `cmip6` is raw: the user has
  to correct it against measurements first.
- **Ask which scenario:** `ssp126` has low emissions, `ssp245` intermediate, `ssp370` high and `ssp585` very high.
  `isimip` does not have `ssp245`. Ask for the model too, or say which one you took.
- Rain (`pr`) is in kg/m²/s: multiply by 86,400 for mm per day. Temperature is in kelvin.
- **`isimip`** has `gfdl-esm4`, `ipsl-cm6a-lr`, `mpi-esm1-2-hr`, `mri-esm2-0` and `ukesm1-0-ll`:

  ```bash
  earthlens download isimip -v pr --start 2030-01-01 --end 2030-12-31 --aoi=6,51,8,53 \
      --option gcm=gfdl-esm4 --option scenario=ssp585
  ```

  - The server cuts the area, and puts requests in a queue. One came after 13 seconds, others were still waiting
    after 9 minutes. Run it in the background, and tell the user.
  - The files hold whole decades: a request for 2030 gives 2021 to 2030.
- **`cmip6`** needs four options, and no `-d` or `-v`:

  ```bash
  earthlens download cmip6 --start 2050-01-01 --end 2050-12-31 --aoi=5,45,15,55 --option source_id=MPI-ESM1-2-HR \
      --option experiment_id=ssp585 --option variable_id=tas --option table_id=Amon
  ```

  - `source_id` is the model. `table_id` is `Amon` for monthly, `day` for daily and `Omon` for the sea.
  - **An area west of 0° longitude does not work.** If the area crosses 0°, its western part is missing, without a
    warning. Leave `--aoi` out: one year of monthly data for the whole world is less than 1 MB for a coarse model.
  - The file has no dates. Its bands are the time steps in order, and the file name has the first and last day.
  - The user has to name the model when they publish.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
