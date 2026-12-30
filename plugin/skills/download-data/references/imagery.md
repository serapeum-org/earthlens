# Imagery

Images from satellites, and maps made from them: radar, weather satellites, vegetation and land cover.

## Satellite images

| Source and dataset | Example band | Grid | Login |
|---|---|---|---|
| `s3` `sentinel-2-l2a` | `B04` (red) | 10 m | no |
| `stac` `earth-search/sentinel-2-l2a` | `red` | 10 m | no |
| `gee` `COPERNICUS/S2_SR_HARMONIZED` | `B4` (red) | 10 m | Earth Engine |

- `stac` and `s3` cut the result to the area, but first fetch the whole tile: 110 km wide, about 200 MB per band and
  date. Prefer `stac`, which deletes it afterwards. `s3` keeps it in the folder `_raw`.
- The same band has a different name in each source. Take it from `datasets show`.
- Ask what the image is for, and how much cloud is acceptable. A few clear scenes are usually better than every scene.
- Images are large. Always check the size first.

## Earth Engine options

Add two options to every `gee` download:

```bash
earthlens download gee ... --option engine=pixels --option nodata=-9999
```

- **`nodata=-9999`:** without it, missing cells, such as clouds or the sea, are stored as 0 and not marked. Zero
  rainfall and no rainfall data then look the same. For images with whole numbers above zero, such as Sentinel-2, use
  `nodata=0`.
- **`engine=pixels`:** without it, `nodata` is ignored.

`gee` makes one file per day. `--cadence monthly` or `yearly` makes one per month or year, and `--cadence raw` makes one
for the whole period:

- `--start` and `--end` take whole days. A time of day is refused.
- With `monthly` or `yearly`, the first and last file hold only the days that were asked for. If one of them is not a
  whole month or year, tell the user.
- If there are several images for one file, it holds their average, or what `default_reducer` in `datasets show` says.
  For IMERG, the file is a mean rate in mm/hr, so multiply a daily file by 24 for the total.
- It leaves out a day without an image, with a warning on stderr. For images, ask for a few weeks, because a single day
  often has none.

## Radar images

Radar works at night and through clouds, so it is a good choice for floods or for places with many clouds.

| Source and dataset | What it is | Size | From | Login |
|---|---|---|---|---|
| `asf` `opera-rtc-s1` | Strength of the signal, corrected for the terrain, 30 m grid | about 7 MB per piece | 2016 | Earthdata |
| `asf` `sentinel-1-grd` | Strength of the signal, original scene | 1 to 1.7 GB per scene | 2014 | Earthdata |
| `asf` `sentinel-1-slc` | The full signal, to measure how the ground moves (InSAR) | 4 to 8 GB per scene | 2014 | Earthdata |
| `gee` `COPERNICUS/S1_GRD` | `VV` in decibels, 10 m grid, cut to the area | small | 2014 | Earth Engine |

- **Which one:** `gee` for a map of a small area. `asf` for the original files, or for InSAR.
- **`asf`** takes the dataset in `--variable`. With `--dataset`, it stops with the message `0`.
  - The area only chooses the scenes. The files are not cut.
  - Always set `max_results`. A dry run needs no login and says how many scenes there are, but not their size.
  - A token alone does not work for the download. The user needs a user name and password, or a `~/.netrc` file. They
    also have to approve the app of the Alaska Satellite Facility once, in their Earthdata profile.
  - `opera-rtc-s1` has one small piece per strip of a scene. It gives only the `VH` signal, not `VV`.
  - Other options are `flight_direction=ASCENDING` or `DESCENDING`, `polarization=VV+VH` and `beam_mode=IW`.

  ```bash
  earthlens download asf -v opera-rtc-s1 --start 2024-06-01 --end 2024-06-15 --aoi=5.6,51.9,5.8,52.1 \
      --option max_results=5
  ```

- For InSAR, `--option reference=<scene name>` finds the scenes that fit one `sentinel-1-slc` scene. Limit them with
  `temporal_baseline=[0,60]` (days) and `perpendicular_baseline=[-100,100]` (metres). No area is needed.

## Weather satellites

| Source and dataset | What it is | Where | Images | Login |
|---|---|---|---|---|
| `s3` `goes` | One channel, cut to the area | the Americas | one per day, at 00:00 UTC | no |
| `goes` `abi-l2-cmip` | One channel, whole image | the Americas | every 5 minutes | no |
| `eumetsat` `msg-hrseviri` | All channels (Meteosat), whole image | Europe, Africa | every 15 minutes, from 2004 | EUMETSAT |
| `eumetsat` `mtg-fci-l1c` | The same from the newest Meteosat | Europe, Africa | every 10 minutes, from September 2024 | EUMETSAT |
| `eumetsat` `msg-cloud-mask` | Where there are clouds | Europe, Africa | every 15 minutes, from 2004 | EUMETSAT |
| `jaxa` `himawari-ahi-fldk` | One channel, whole image | Asia and the Pacific | every 10 minutes, only the last 30 days | JAXA P-Tree |

- For clouds, take channel `C13` (heat, in kelvin), which works day and night. `C02` is visible light. It is dark at
  night, and 00:00 UTC is evening or night in the Americas.
- **The satellite over America changed in April 2025.** After that, `s3` finds nothing, unless you name the new one:

  ```bash
  earthlens download amazon-s3 -d goes -v C13 --start 2026-12-28 --end 2026-12-28 --aoi=-80,25,-78,27 \
      --option bucket=noaa-goes19
  ```

  In `goes` `abi-l2-cmip` it is the other way round: before April 2025, add `--option satellite=16`.
- **`goes` `abi-l2-cmip`** can choose the time of day. This gives one image of 4 MB, for the United States:

  ```bash
  earthlens download goes -d abi-l2-cmip -v C13 --start "2026-12-28 12:00" --end "2026-12-28 12:04"
  ```

  - **Always name the channel with `-v`.** Without it, you get all 16. The dry run shows it as `products`.
  - A full day of one channel is 288 images. `--option domain=F` gives the whole disk.
- **`eumetsat`** gives whole files, not cut: about 180 MB per image for `msg-hrseviri` and 1 GB for `mtg-fci-l1c`. Give
  hours, not only days. The user has to accept the licence of each dataset in the EUMETSAT portal.
- **`himawari-ahi-fldk`** goes in `--variable`. Choose the channel with `--option "bands=['B13']"`.
- `inspect_file.py` cannot read the whole images. Tell the user before the download that `msg-hrseviri`, `mtg-fci-l1c`
  and `himawari-ahi-fldk` need a special program, such as the Python package `satpy`. EUMETSAT can cut and convert its
  files first, but only from Python: see the
  [Data Tailor page](https://serapeum-org.github.io/earthlens/latest/reference/eumetsat/data-tailor/).

## Vegetation, surface temperature and other products

| Source and dataset | What it is | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `stac` `planetary-computer/modis-13Q1-061` | How green the land is (NDVI, EVI) | 250 m | 8 days | 2000 | no |
| `jaxa` `sgli-ndvi-d-monthly` | The same (NDVI) | 0.025° | monthly | 2018 | no |
| `jaxa` `modis-ndvi-monthly` | The same (NDVI) | 0.05° | monthly | 2002 | no |
| `jaxa` `sgli-lst-d-daily` | Temperature of the land surface by day, in kelvin | 0.025° | daily | 2018 | no |
| `earthdata` `MOD13Q1_061` | NDVI and EVI, original files | 250 m | 16 days | 2000 | Earthdata |

- NDVI goes from -1 to 1. Higher is greener. For NDVI on a 10 m grid, see
  [Images worked out on a server](#images-worked-out-on-a-server).
- The temperature of the surface is not the temperature of the air. Clouds leave gaps in it.
- **`stac` MODIS:** add `--option epsg=4326` for lon/lat. The file stores NDVI × 10,000, but its built-in scale is
  wrong. A program that uses it, such as `inspect_file.py`, shows up to 90,000,000: divide that by 100,000,000.

  ```bash
  earthlens download stac -d planetary-computer/modis-13Q1-061 -v 250m_16_days_NDVI --start 2024-06-25 \
      --end 2024-06-30 --aoi=5.6,51.95,5.8,52.1 --option epsg=4326
  ```

- **`jaxa`** takes the dataset in `--variable`, and always needs `resolution`, in cells per degree: 40 for `sgli`, 20
  for `modis`. Without it, the message is `Please use method filterResolution before filterBounds`.

  ```bash
  earthlens download jaxa -v sgli-ndvi-d-monthly --start 2024-07-01 --end 2024-07-31 --aoi=5,44,10,49 \
      --option resolution=40
  ```

  - One request gives one time step: a single month or day. For more, send one request each, with its own `--out`,
    because the file names have no date.
  - If a cell is missing, `inspect_file.py` shows `null` for `min` and `max`, even when the other cells are fine.
  - `--json` prints progress first. The JSON is the last line.
  - Datasets with `"protocol": "gportal"` in `datasets show` do not work now, because JAXA closed their search service.
- **`earthdata`** has about 8,000 NASA datasets, such as lights at night (`VNP46A2_2`) and forest height
  (`GEDI02_A_002`). It needs Python 3.12, and gives whole files, not cut, with every band.

## Land cover

| Source and dataset | Variable | Grid | Year | Login |
|---|---|---|---|---|
| `s3` `esa-worldcover` | `map` | 10 m | 2021 | no |
| `gee` `ESA/WorldCover/v100` | `Map` | 10 m | 2020 | Earth Engine |
| `gee` `MODIS/061/MCD12Q1` | `LC_Type1` | 500 m | each year from 2001 | Earth Engine |

- Use `s3` for a detailed map, and `MCD12Q1` for changes over the years. WorldCover 2020 (v100) and 2021 (v200) are two
  versions of the map, so a difference between them is not always a real change.
- `s3` always gives 2021, **whatever the dates are**, but it needs dates:

  ```bash
  earthlens download s3 -d esa-worldcover -v map --start 2021-01-01 --end 2021-12-31 --aoi=5.6,51.9,5.7,52
  ```

- It first fetches the whole tile of 3° by 3°, such as 55 MB, and keeps it in the folder `_raw`. An area over several
  tiles gives several files.
- The values are codes, not amounts, so never average them. WorldCover: 10 trees, 20 shrubs, 30 grass, 40 crops,
  50 buildings, 60 bare, 70 snow and ice, 80 water, 90 wetland, 95 mangroves, 100 moss. For the others, see `classes` in
  `earthlens datasets show gee MODIS/061/MCD12Q1 --json`.
- For land cover in `gee`, use `--option nodata=0`.

## Images worked out on a server

These combine many images on the server and send only the result, so the download is small.

| Source and dataset | What it is good for | Grid | Login |
|---|---|---|---|
| `openeo` `sentinel-2-l2a` | One image without clouds from several weeks, or NDVI per month | 10 m | Copernicus Data Space |
| `openeo` `sentinel-1-grd` | Radar signal, corrected and cut to the area | 10 m | Copernicus Data Space |
| `sentinel_hub` `sentinel-2-l2a` | A quick picture or an index such as NDVI | 10 m | Copernicus Data Space |

- **`openeo`:** `--option process=` chooses the recipe:

  ```bash
  earthlens download openeo -d sentinel-2-l2a --start 2024-06-01 --end 2024-08-31 --aoi=3.67,40.4,3.72,40.45 \
      --option process=sentinel-2-l2a-cloud-masked-composite
  ```

  - The others are `sentinel-2-l2a-ndvi-monthly`, `sentinel-1-grd-sigma0`, `sentinel-5p-no2-monthly` and
    `sentinel-3-olci-chlorophyll-monthly`. Do not add `--variable`: the recipe has its own bands.
  - Without a recipe, you get the images themselves. For Sentinel-2, limit them with `--option max_cloud_cover=20`.
  - For a large area or a long period, add `--option execute=batch`. The normal way has a size limit.
  - The first time, it prints a link and a code. The user opens the link in a browser and logs in.
- **`sentinel_hub`:** give a recipe as the dataset, such as `-d sentinel-2-l2a-ndvi`. The others end in `-true-colour`,
  `-false-colour`, `-ndwi` (water), `-ndmi` (moisture), `-nbr` (burnt land) or `-ndsi` (snow).
  - `datasets show` does not know the recipes, but they work. With only `sentinel-2-l2a`, the dry run passes and the
    download fails.
  - The recipes do not remove clouds. You get the newest image of the period. For the clearest one, add
    `--option mosaicking_order=leastCC`.
  - `--option resolution=20` is the cell size in metres. The default is 10.
  - Each account has a quota, so keep the area and the period small.
