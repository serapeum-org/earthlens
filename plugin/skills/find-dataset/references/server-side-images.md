# Images worked out on a server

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
