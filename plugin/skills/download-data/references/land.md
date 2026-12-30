# Land

## Elevation

| Source and dataset | What it is | Grid | Login |
|---|---|---|---|
| `dem` `cop-dem-glo-30` | Surface height, including trees and buildings | 30 m | no |
| `dem` `cop-dem-glo-90` | The same, coarser | 90 m | no |
| `fabdem` `fabdem` | Ground height, with trees and buildings removed | 30 m | no |

- For flood or river modelling, ground height is usually what the user needs, so suggest FABDEM. Its licence
  (CC BY-NC-SA 4.0) does not allow commercial use.
- Elevation does not change over time, so do not ask for dates.
- `dem` gives whole 1° by 1° tiles and does not cut them to the area. Tell the user.
- `fabdem` takes only an area. Do not pass `--dataset` or `--variable`, because it rejects both.
- FABDEM comes in 10° by 10° files of 0.8 to 2.4 GB. Even a small area needs a whole file, so warn the user first.
