# Disasters and their losses

| Source and dataset | What it is | Where | Period | Login |
|---|---|---|---|---|
| `gdacs` `FL` | Alerts for floods, as points. Also `EQ`, `TC` (cyclones), `VO` (volcanoes), `WF` (fires), `DR` (droughts) | world | up to today | no |
| `emdat` `emdat:events` | Deaths, people affected and damage, one row per disaster | world | 1900 to 2024 | no |
| `emdat` `gdis:points` | Places of natural disasters, as points | world | 1960 to 2018 | Earthdata |
| `hanze` `River` | Floods with deaths, people affected and losses | Europe | 1871 to 2025 | no |
| `flodis` `damages` | Floods from `emdat` that a satellite also saw, with the people and infrastructure in the water | world | 2000 to 2018 | no |

- **Which one:** `gdacs` for recent disasters, `emdat` for losses, `hanze` for floods in Europe.
- **Where the dataset goes:** in `--variable` for `gdacs` and `emdat`, in `--dataset` for `flodis`, in `--option` for
  `hanze`. A country is a code of three letters for `emdat` and `flodis`, and of two letters for `hanze`.
- **`gdacs` finds at most 100 alerts**, the newest ones, and only then cuts to the area. So even a short result can be
  incomplete. If stderr says `hard cap`, use shorter periods or fewer types. Without `alert_level`, small events come
  too:

  ```bash
  earthlens download gdacs -v TC -v FL --start 2024-01-01 --end 2024-12-31 --option "alert_level=[Orange, Red]"
  ```

  - `severity` is the magnitude for `EQ` and km/h for `TC`. For floods it is 0: use `alert_level`.
  - Points are the centre of an event, not the area it hit. For a complete list of earthquakes, use `fdsn`.
- **`emdat`: use the country, not an area.** Only 1 in 10 events has coordinates, and an area drops all the others. With
  an area, there are no droughts or wildfires at all:

  ```bash
  earthlens download emdat -v emdat:events --start 2000-01-01 --end 2010-12-31 \
      --option hazard=flood --option country=BGD
  ```

  - Only the years of the dates count. Damage is in thousands of US dollars, and it is empty for almost 4 of 5 events.
  - **The licence is strict:** free only for research, teaching and information by universities, non-profit institutes,
    international public organisations, governments and media. Other use needs a paid agreement with CRED. Nobody may
    pass the database on. Always tell the user.
  - `gdis:points` is CC-BY-4.0. Avoid `gdis:polygons`: it is a download of 2.2 GB.
- **`hanze`:** the filters are `country`, `region` (NUTS-3 code), `flood_type` (`River`, `Flash`, `Coastal`,
  `River/Coastal`) and an area. Greece is `EL` and the United Kingdom is `UK`:

  ```bash
  earthlens download hanze --start 1990-01-01 --end 2020-12-31 --option "country=[DE, NL]" --option flood_type=River
  ```

  - It gives a table. For a map of the regions with their number of floods, add `--option with_geometry=true`.
  - Compare years with `Losses (real value)`, in euros of 2025. More than half of the losses are empty. The figures are
    a beta version. The licence is CC-BY-4.0.
- **`flodis`:** filter with `--option country=MOZ`. An area does nothing. `-d displacement` has the people who had to
  leave their homes, from 2008. The licence is CC-BY-4.0.
