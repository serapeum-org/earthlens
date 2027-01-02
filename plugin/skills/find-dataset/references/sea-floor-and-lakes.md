# Sea floor and lake depth

| Source and dataset | What it is | Where | Grid | Login |
|---|---|---|---|---|
| `bathymetry` `emodnet` | Depth of the sea floor, newest release | seas of Europe and the north-east Atlantic | about 115 m | no |
| `bathymetry` `etopo1_ice` | Depth of the sea floor and height of the land, with the ice sheets | world | about 1.9 km | no |
| `bathymetry` `etopo1_bedrock` | The same, with the ground under the ice sheets | world | about 1.9 km | no |
| `gee` `projects/sat-io/open-datasets/GLOBathy/GLOBathy_bathymetry` | Depth of lakes | world | 30 m | Earth Engine |

- In the seas of Europe, use EMODnet. ETOPO1 is too coarse for a harbour or a small bay.
- `bathymetry` is in metres, and **below sea level is negative**: a depth of 50 m is -50. GLOBathy gives the depth as a
  positive number.
- `bathymetry` needs no dates, and the server cuts the area.
- EMODnet covers longitude -70.5 to 43 and latitude 11 to 90. Cells outside are 0, which looks like sea level.
- Do not use `gebco_2020`. Its server no longer has it, so the request fails with a 404 error.
- The ETOPO1 server is slow, from 20 seconds to over a minute. If it does not answer, try once more.
- Licence: EMODnet is free with attribution. ETOPO1 is in the public domain.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
