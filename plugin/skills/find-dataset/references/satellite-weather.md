# Weather from satellites

For images of clouds, see [weather-satellites.md](weather-satellites.md). `goes` also has products made from the images,
for the Americas and the Pacific:

| Source and dataset | What it is | Time step | Login |
|---|---|---|---|
| `goes` `abi-l2-tpw` | Water vapour in the air | 5 minutes | no |
| `goes` `abi-l2-acha` | Height of the cloud tops | 5 minutes | no |
| `goes` `abi-l2-dmw` | Wind, from clouds that move | 15 minutes | no |
| `goes` `abi-l2-lst` | Temperature of the land surface | hourly | no |

```bash
earthlens download goes -d abi-l2-tpw --start 2026-12-28T10:00:00 --end 2026-12-28T10:59:00
```

- Give hours, not only days. The files are small, but one day has 288 of them, or 576 for `abi-l2-dmw`.
- The area is not cut. You get the United States, or with `--option domain=F` the whole disk that the satellite sees.
- For the Pacific, add `--option satellite=west`. Before April 2025, add `--option satellite=16`.
- `abi-l2-rrqpe` (rain) has no files after 2 November 2026.
- `inspect_file.py` cannot read these files.
