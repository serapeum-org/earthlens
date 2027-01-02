# Protected areas

`wdpa` gives national parks and other protected areas as polygons. It needs a token (`WDPA_TOKEN`), even for a dry run.

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `wdpa` `KEN` | Protected areas of Kenya. Any country works, by its code of three letters | shapes | Protected Planet |

- You always get the whole country. **An area is ignored.**
- `--start` and `--end` are required, but have no effect. The data is the current list.
- For a single protected area, give its WDPA number in `--variable`.
- Areas that are only known as a point are left out.
- Commercial use needs written permission, sharing the data is restricted, and the user has to cite it. Tell the user
  before the download.
