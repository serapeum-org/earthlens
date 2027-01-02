# Storms

| Source and dataset | Where | Records | Login |
|---|---|---|---|
| `tropycal` `north_atlantic` | Atlantic, Caribbean, Gulf of Mexico | IBTrACS or HURDAT2 | no |
| `tropycal` `west_pacific` | Typhoons | IBTrACS | no |
| `tropycal` `all` | World | IBTrACS | no |

These are tracks of tropical storms: hurricanes, typhoons and cyclones. Winter storms are not in it.

```bash
earthlens download tropycal -v north_atlantic --start 2024-09-20 --end 2024-10-15 --option source=hurdat \
    --option geometry=track
```

- The region goes in `--variable`. The others are in `earthlens datasets list --provider tropycal --json`.
- `geometry=track` gives one line per storm. Without it, you get one point for every 6 hours, with wind (`vmax_kt`, in
  knots), pressure (`mslp_hpa`) and category.
- With an area, you only get the points inside it, not the whole path of the storm.
- `hurdat` is the record of the US hurricane centre, only for `north_atlantic` and `east_pacific`. The default,
  `ibtracs`, covers all regions from 1848 and is slower.
- With `--json`, two lines of other text come first. The JSON is the last line.
