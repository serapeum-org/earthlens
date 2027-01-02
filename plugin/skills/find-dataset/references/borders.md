# Borders

| Source and dataset | What it is | Where | Login |
|---|---|---|---|
| `admin` `geoboundaries:adm1` | Provinces of one country, in detail. `adm0` is the country, `adm2` to `adm5` are smaller units | world | no |
| `admin` `natural_earth:countries` | All countries in one file, simple shapes | world | no |
| `admin` `tiger:county` | Counties. Also `tiger:state` and `tiger:tract` | United States | no |
| `overture` `divisions` | Every border around a place, from country to neighbourhood | world | no |

- **For the regions of one country, take `geoboundaries` without asking,** and say so. The others are for other needs:
  all countries in one file, the United States, or everything around a place. Offer the `cod-ab` borders of `hdx` only
  to users who do aid work.
- **An area does nothing with `admin`.** You always get the whole country or the whole world:

  ```bash
  earthlens download admin -d geoboundaries:adm1 --option country=KEN
  ```

- Not every country has all levels: `404` for `geoboundaries` means that this one does not exist.
- `natural_earth:countries` is coarse. Add `--option scale=10m` for the most detail. Sometimes the command prints its
  result but does not end. The files are complete then, so stop it.
- `tiger:tract` needs the FIPS number of the state, such as `--option state=06` for California.
- `overture` `divisions` gives whole shapes, not cut to the area: 26 MB for 1 km of a city.
- `cgaz:adm0`, `cgaz:adm1` and `cgaz:adm2` are the whole world without gaps, in one file of 145 to 240 MB.
- Licences: `geoboundaries` and `cgaz` are CC-BY-4.0. `natural_earth` and `tiger` are in the public domain.
