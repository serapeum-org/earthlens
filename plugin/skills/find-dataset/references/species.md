# Plants and animals

For species in the sea, there is also `obis`: see [below](#species-in-the-sea).

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `gbif` `birds` | Sightings of birds. Also `mammals`, `animals`, `plants` and `fungi` | points | no |
| `iucn` `KE` | How threatened the species of a country are (Red List). `KE` is Kenya | table | IUCN |

```bash
earthlens download gbif -v birds --start 2020-01-01 --end 2020-12-31 --aoi=-0.1,51.5,0,51.6 --option max_records=5000
```

- **`gbif`:** for one species, use `-v "taxon:Panthera leo"`, with the scientific name.
  - `max_records` is the limit, at most 100,000. stderr says if there are more: `matched 46973 records; capped at 5000`.
  - **A capped result is not a fair sample.** In a test for all of 2020, the first 600 were all from January. Suggest a
    smaller area or a shorter period.
  - If there are none, you still get a file, with 0 features.
  - Some records do not allow commercial use, and earthlens does not warn. Look for `by-nc` in the `license` column.
  - Sightings show where people looked, not where the species lives.
- **`iucn`** needs a token (`IUCN_TOKEN`), also for `--dry-run`. Dates are required, but have no effect.
  - For one species, use `-v "species:Panthera leo"`. The rows are its assessments. The current one has `latest` true.
  - For a country, use `-v country:KE`, with a code of two letters. **You get only the first 100 assessments**, so do
    not call it the full list.
  - No commercial use, and no sharing of the data without written permission from the IUCN.

## Species in the sea

`obis` gives sightings of animals and plants in the sea as points, with no login.

```bash
earthlens download obis -v "species:Mola mola" --start 2010-01-01 --end 2020-12-31 --aoi=-20,40,0,55 --option size=2000
```

- The species goes in `--variable`, as `species:` and its scientific name. A few have a common name, such as
  `blue-whale`: see `earthlens datasets list --provider obis --ids-only`.
- `size` is the largest number of sightings. If the result has exactly that many, there are more: say so.
- Sightings show where people looked, not where the species lives.
- Most records are CC-BY. A `LicenseWarning` means that some do not allow commercial use. Pass it on.
