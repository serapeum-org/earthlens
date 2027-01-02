# Soil

`soilgrids` has soil maps of the world on a 250 m grid, with no login and no dates. The server cuts the area.

| Source and dataset | What it is | Divide by | To get |
|---|---|---|---|
| `soilgrids` `clay` | Part of the soil that is clay | 10 | % |
| `soilgrids` `sand` | Part of the soil that is sand | 10 | % |
| `soilgrids` `soc` | Organic carbon | 10 | g/kg |
| `soilgrids` `phh2o` | pH in water | 10 | pH |
| `soilgrids` `bdod` | Weight of dry soil for its volume (bulk density) | 100 | kg/dm³ |
| `soilgrids` `nitrogen` | Nitrogen | 100 | g/kg |

- **The files hold whole numbers that have to be divided first**, as the table says. A pH of 65 is 6.5. Always tell the
  user. For the others, divide by 10: `silt` (%), `cfvo` (stones, % of the volume), `cec` (cmol(c)/kg), `ocd` (kg/m³)
  and `ocs` (kg/m²).
- Each property gives six files, one per depth. Choose the depths:

  ```bash
  earthlens download soilgrids -v clay -v phh2o --aoi=5.6,51.9,5.8,52.1 --option "depths=['0-5cm','5-15cm']"
  ```

  The others are `15-30cm`, `30-60cm`, `60-100cm` and `100-200cm`. `ocs` has only `0-30cm`.
- The values are the mean of a prediction, not measurements. For the uncertainty, add
  `--option "quantiles=['Q0.05','mean','Q0.95']"`.
- The licence is CC-BY-4.0. The user has to cite SoilGrids 2.0 (Poggio et al., 2021).
