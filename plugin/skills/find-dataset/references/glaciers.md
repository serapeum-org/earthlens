# Glaciers

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `glaciers` `rgi:outlines` | One outline per glacier, with its date, area and height | shapes | no |
| `glaciers` `glims:outlines` | Outlines of the same glaciers in different years | shapes | no |
| `glaciers` `wgms:mass_balance` | Ice gained or lost, per glacier and year, in metres of water | table | no |
| `glaciers` `wgms:front_variation` | How far the end of a glacier moved, in metres. Negative is a retreat | table | no |

- For a map of glaciers, use `rgi:outlines`. In `glims:outlines`, a glacier appears several times: compare `src_date`.
- `glims:outlines` needs an area. `--option max_features=200` limits it. If you get exactly that many, there are more.
- The two tables cover only glaciers that somebody measured. Filter them by area, or by a part of the name:

  ```bash
  earthlens download glaciers -v wgms:front_variation --option glacier_name=aletsch
  ```

- No dates are needed, and `--start` and `--end` do not filter the rows.
- RGI and GLIMS are CC-BY-4.0. The citation is printed on stderr.
