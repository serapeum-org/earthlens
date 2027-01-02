# Air quality

| Source and dataset | Where | Stations | Time step | Login |
|---|---|---|---|---|
| `eea_aq` `pm25` | Europe | official | hourly or daily, from 2002 | no |
| `airnow` `pm25` | United States, Canada | official | hourly | AirNow |
| `openaq` `pm25` | World | official and low-cost | hourly to yearly | OpenAQ |
| `sensor_community` `pm25` | World, many in European cities | low-cost, run by citizens | every few minutes | no |

All of these give a table. The pollutant goes in `--variable`: `pm25`, `pm10`, `no2`, `o3`, `so2` or `co`.

- **`eea_aq`** works per country, not per area. Give the two letters of the country:

  ```bash
  earthlens download eea-aq -v pm25 --start 2024-06-01 --end 2024-06-30 --option country=MT
  ```

  - The table has no coordinates, so you cannot pick a city or make a map. Say so.
  - It first downloads many years of the whole country. Malta took 12 seconds, a large country can be gigabytes.
  - `agg_type` tells whether a row is an hour or a day. Invalid measurements are empty.
- **`airnow`** gives the amount in `value` and the US air quality index in `aqi`.
- **`openaq`** gives daily means. For others, add `--cadence hourly`, `monthly`, `yearly` or `raw`. It stops at 500
  stations: change that with `max_locations`.
- **`sensor_community`** has `pm25`, `pm10`, `pm1`, `temperature`, `humidity` and `pressure`. It is not official data.
  - It only finds sensors that send data now, also when you ask for an old date. The newest day is yesterday.
  - If a large city gives an empty table, its list of live sensors is probably down. Do not say that there are none.
  - The licence (ODbL) asks for credit, and to share changed data under the same licence.
