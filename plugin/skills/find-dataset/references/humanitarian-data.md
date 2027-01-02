# Humanitarian data

| Source and dataset | What it is | Login |
|---|---|---|
| `hdx` `acled-political-violence` | Conflict events and deaths per month and district, one Excel file of 43 MB | no |
| `hdx` `cod-ab-kenya` | Official borders for aid work, for one country | no |
| `hdx` `hotosm-uganda-roads` | OpenStreetMap roads of one country | no |

- `hdx` is the UN's data exchange. It gives whole files as they are. An area and dates do nothing.
- **Any HDX dataset works, also when the catalog does not list it.** The id is the last part of its web address on
  `data.humdata.org`. Choose the format with `--variable`. Without it, you can get every file:

  ```bash
  earthlens download hdx -d cod-ab-kenya -v GeoJSON
  ```

- **Files of borders are ZIP archives with a wrong ending**, such as `.geojson.zip.geojson`. Rename them to `.zip` and
  unpack them before you check them.
- The dry run does not know the size, and `wfp-food-prices` is 226 MB. Look at the dataset's page.
- Some datasets are old: `wfp-food-prices` stops in 2021 and `undp-gender-inequality-index` in 2014. Check the years,
  and tell the user.
- Each dataset has its own licence, on its page. For `acled`, the user has to agree to ACLED's terms of use.
