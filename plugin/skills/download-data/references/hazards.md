# Hazards

## Earthquakes

`fdsn` gives earthquakes as points, with no login. The catalog goes in `--variable`, not in `--dataset`:

```bash
earthlens download fdsn -v USGS --start 2024-01-01 --end 2024-01-31 --aoi=135,30,146,42 --option min_magnitude=5
```

- The whole end date is included, so this example covers all of January.
- Without `min_magnitude`, it leaves out small earthquakes. The limit is 4.5 for `USGS`. For the others, see
  `default_min_magnitude` in `earthlens datasets show fdsn <catalog> --json`.
- `USGS` covers the whole world. `earthlens datasets list --provider fdsn --json` has the others.
