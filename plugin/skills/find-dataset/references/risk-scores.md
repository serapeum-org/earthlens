# Risk scores per country

| Source and dataset | What it is | Login |
|---|---|---|
| `risk_indicators` `thinkhazard:all` | Level of 11 hazards, from very low to high | no |
| `risk_indicators` `inform:risk` | One score for the risk of a crisis, from 0 to 10 | no |
| `risk_indicators` `gfw:tree_cover_loss` | Hectares of forest lost per year | Global Forest Watch |

```bash
earthlens download risk-indicators -v thinkhazard:all --option country=KEN
```

- The dataset goes in `--variable`, and the country is a code of three letters.
- Give one dataset at a time. The result is a table for the whole country. An area does nothing.
- Without a country, `inform:risk` returns all countries. Its parts are `inform:hazard_exposure`,
  `inform:vulnerability` and `inform:coping_capacity`.
- `inform:climate_risk` comes from another model. Do not compare it with `inform:risk`.
- INFORM comes from JRC. `No INFORM Risk release workbook link found` can mean that the JRC site is closed.
