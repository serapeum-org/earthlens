# Climate indices

| Source and dataset | What it is | Unit | Login |
|---|---|---|---|
| `climate_indices` `oni` | El Niño and La Niña, as a 3-month mean | °C | no |
| `climate_indices` `nao` | North Atlantic Oscillation | none | no |
| `climate_indices` `pdo` | Pacific Decadal Oscillation | none | no |

- One number per month for the whole world, as a table. An area is ignored.
- The index goes in `--variable`, which you can repeat. There are 10, among them `soi`, `ao`, `pna` and `amo`.
- Empty values at the end are not published yet. In late December 2026, `nao` ended in July and `oni` in October.
