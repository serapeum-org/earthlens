# The sea

| Source and dataset | Example variable | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `cmems` `cmems_mod_glo_phy_my_0.083deg_P1D-m` (GLORYS12) | `thetao` | 0.083° | daily mean | 1993 | Copernicus Marine |
| `cmems` `cmems_mod_glo_phy_anfc_0.083deg_P1D-m` | `zos` | 0.083° | daily mean, with forecast | 2022 | Copernicus Marine |
| `cmems` `METOFFICE-GLO-SST-L4-REP-OBS-SST` (OSTIA) | `analysed_sst` | 0.05° | daily | 1981 | Copernicus Marine |
| `cmems` `cmems_obs-sl_glo_phy-ssh_my_allsat-l4-duacs-0.125deg_P1D` | `sla` | 0.125° | daily | 1993 | Copernicus Marine |
| `cmems` `cmems_mod_glo_bgc_my_0.25deg_P1D-m` | `chl` | 0.25° | daily mean | 1993 | Copernicus Marine |
| `erddap` `NOAA_DHW` | `CRW_SSTANOMALY` | 0.05° | daily | see the server | no |

- **Which one:** GLORYS12 has temperature (`thetao`), salinity (`so`), currents (`uo`, `vo`) and sea level (`zos`) at
  many depths. OSTIA is the better choice for only the surface temperature. `sla` is the sea level from satellites,
  and `chl` is chlorophyll.
- **Without a login:** `erddap` `NOAA_DHW` has how much warmer the surface is than usual, and the heat stress on corals
  (`CRW_DHW`). It does not have the temperature itself. For that, `ecmwf` `reanalysis-era5-single-levels` with
  `sea-surface-temperature` needs a CDS login, see [era5.md](era5.md).
- OSTIA is in kelvin, GLORYS12 in °C. Tell the user the unit.
- `cmems` cuts the area on the server, so a small box gives a small file. It has seas of Europe and the Arctic in finer
  grids: `earthlens datasets search mediterranean --limit 10 --json`.
- **Datasets with depths:** always limit them, or the file holds all 50 levels. The numbers are metres:

  ```bash
  earthlens download cmems -d cmems_mod_glo_phy_my_0.083deg_P1D-m -v thetao --start 2020-01-01 --end 2020-01-07 \
      --aoi=-10,30,-4,36 --option minimum_depth=0 --option maximum_depth=1
  ```

- Licence: `cmems` is free for every use, with attribution. The NOAA dataset is in the public domain.
