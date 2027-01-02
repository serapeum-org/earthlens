# Measurements at sea

| Source and dataset | What it is | Time step | Login |
|---|---|---|---|
| `argo` `phy` | Temperature and salinity at depths down to 2,000 m, from floats that drift | every 10 days per float | no |
| `argo` `bgc` | The same with oxygen, chlorophyll, nitrate and others, from fewer floats | every 10 days per float | no |
| `erddap` `global_daily_rqds` | Sea level at the coast, from tide gauges, checked | daily | no |
| `erddap` `global_daily_fast` | The same, sooner and less checked | daily | no |
| `erddap` `cwwcNDBCMet` | Weather and water temperature (`WTMP`) from buoys | varies | no |

All of these give a table, not a grid.

- **`argo`:** the parameters go in `--variable`, but you always get every column. One float needs no area:

  ```bash
  earthlens download argo -v float:6902746 --start 2020-01-01 --end 2020-12-31
  ```

  It is slow: ten days over a box of 5° took almost two minutes. Users who publish have to name the Argo Program.
- **Tide gauges** come in millimetres. They are free with citation.
- **`erddap` names are case-sensitive**, and each dataset sits on its own server. If one server does not answer, tell
  the user and do not try another dataset without asking.
