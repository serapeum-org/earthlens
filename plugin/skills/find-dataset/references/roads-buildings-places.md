# Roads, buildings and places

| Source and dataset | What it is | Largest area | Login |
|---|---|---|---|
| `osm` `live:roads` | Roads and paths of today. Also `live:buildings`, `live:hospitals`, `live:schools`, `live:cafes` | a town | no |
| `osm` `bulk:buildings` | One layer for a region or country. Also `bulk:roads`, `bulk:pois`, `bulk:landuse`, `bulk:natural` | a country | no |
| `overture` `buildings` | Buildings, many with height and type | 0.5 square degrees | no |
| `overture` `places` | Shops, offices, sights and other places, with a category | 9 square degrees | no |
| `overture` `transportation` | Roads and railways | 0.5 square degrees | no |

- **Which one:** `osm` `live:` is the fastest for a small area, and has every OpenStreetMap tag, such as name, road type
  and speed limit. `overture` `places` has more businesses. For a whole country, take `osm` `bulk:`.
- **`osm` `live:`** uses a free public server that can be slow or refuse requests. 1 km of a city took 9 to 17 seconds.
  Keep the area small, send one request at a time, and after a refusal wait some minutes:

  ```bash
  earthlens download osm -v live:roads --aoi=4.89,52.365,4.905,52.375
  ```

  - `live:roads` has footpaths and cycle paths too. The type is in `highway`.
  - It leaves out shapes that are made of several parts, so some large buildings and hospitals are missing.
  - For something else, give an Overpass query, with the quotes exactly as here. The `-v` is still needed, and only
    gives the file its name:

    ```bash
    earthlens download osm -v live:cafes --aoi=4.87,52.355,4.905,52.375 \
        --option "query='[out:json][timeout:60];(nwr[\"tourism\"=\"museum\"]({bbox}););out geom;'"
    ```

- **`osm` `bulk:`** first downloads the whole region: 9 MB for Malta, 1.4 GB for the Netherlands. Then it cuts to the
  area. Name the region as on `download.geofabrik.de`:

  ```bash
  earthlens download osm -v bulk:buildings --option region=europe/andorra --aoi=1.5,42.5,1.55,42.52
  ```

  It gives **only shapes**, without names, types or any other tag. If the user needs those, use `live:` or `overture`.
- **`history:` datasets of `osm` do not work.** Their server closed in November 2026. Do not offer them.
- **`overture`:** ask for GeoPackage, because the default `.parquet` files cannot be checked with `check-files`:

  ```bash
  earthlens download overture -d places --aoi=4.89,52.365,4.905,52.375 --option file_format=gpkg \
      --option "where=basic_category = 'restaurant' AND confidence > 0.7"
  ```

  - It is slow, also for a tiny area. For 1 km, places took 20 seconds, roads 50 and buildings 2 minutes. `where` makes
    the file smaller, not the download faster.
  - Places have a `confidence` from 0 to 1, and some are closed for good: see `operating_status`.
  - It is always the newest version, and dates do nothing.
- **Licence:** all `osm` data, and `overture` rows with `ODbL-1.0` in `license_id`, need the credit "© OpenStreetMap
  contributors". A database made from them has to be shared under the same licence. Tell the user.
