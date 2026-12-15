# GP-FET — Freight Estimate Tool

Web-based freight rate estimator for GP. Looks up truck, rail and intermodal (container) rates by origin
facility and destination, with Google Maps mileage and a % adjustment slider.

## Files

- **`index.html`** — single-page web app. Open directly or host on GitHub Pages.
- **`rates.json`** — rate database loaded at runtime.

## Data Sources

| Mode  | Source file                | Rows    |
|-------|----------------------------|---------|
| TRUCK | `FR00_Gen_2.xlsx`          | 5,999   |
| RAIL  | `GP_Rail_Freight.xlsx`     | 158,572 |

Total: 164,571 rate rows in `rates.json` (~16 MB).

## rates.json schema

```json
{
  "rates": [
    [mode, uom, rate, flat, currency, minCharge, bandMin, bandMax, equip,
     origLoc, origStateField, origCountry,
     destLoc, destStateField, destPostal, destCountry],
    ...
  ],
  "origin_zips": { "ROME,GA,US": "30161", ... }
}
```

- `mode`: `"TRUCK"`, `"RAIL"` or `"INTERMODAL"` (53CN000 / 40CN000HV container rows)
- `uom`: `"MI"` (per-mile) or `"FC"` (flat charge)
- `rate`: per-mile rate (when uom = MI)
- `flat`: flat charge per load (when uom = FC) — for rail this is the Grand Total
- `equip`: equipment code (e.g. `48FT000`, `60BX000HV`, `73RF000`, `B60`, `C73`)
- `origLoc` / `destLoc`: `"CITY,ST,COUNTRY"` format (uppercase)
- `bandMin`/`bandMax`: trip-mile band (when a rate only applies in a mile range)

## Rate matching logic

1. Filter by selected mode (TRUCK/RAIL/INTERMODAL; intermodal prices like a truck).
2. For RAIL, optionally filter by equipment group (Boxcar/Centerbeam/All/Compare).
3. Score each rate row 0–33: origin match (×10) + destination match (×1).
   - City+state exact match = 3, state-only = 2, blank/wildcard = 1.
4. Drop rows whose mileage band doesn't include the calculated trip miles.
5. Tiebreak by equipment priority (60BX000HV > 60BX000 > 50BX000, etc.).
6. **ZIP beats city (Truck and Intermodal, since 2026-12-15).** When a destination ZIP is entered and a
   ZIP-specific record (full 5-digit US ZIP or 6-character Canadian postal code, with no city) equals that ZIP
   exactly, that record wins over a city-level record at the same geographic score, even if the city rate is
   cheaper. A 3-digit ZIP-prefix record is a catch-all and keeps its old rank; a 5-digit record that only shares
   the first 3 digits with the entered ZIP does not count as exact. With no ZIP entered, behaviour is unchanged.
   Rail is not affected. B-Train rows carry both a city and a postal code and are matched by city, so the rule
   does not change B-Train quotes.

## Rail equipment grouping

Handles both long-form codes (`60BX000HV`, `73RF000HH`) and short-form codes
(`B60`, `B63`, `H63`, `C73`, `H73`, `F60`) found in KBX rail data.

- **BOXCAR**: codes containing `BX`/`CH`, or starting with `B`/`H` followed by digits
- **CENTERBEAM**: codes containing `RF`/`BF`, or starting with `C`/`F`/`HF` followed by digits

## Intermodal mode (53' / 40' container)

Third mode button next to Truck and Rail (added 2026-12-15). Source: container rates in the DA "MRSX" export,
equipment 53CN000 (53' domestic container) and 40CN000HV (40' container, Savannah drayage).

- **build_fr00.py** passes the literal MRSX codes 53CN000 / 40CN000HV straight through (they are not in the
  Equipment Conversion Table, so they used to be dropped and only the older DC53 copies reached FR00). A literal
  53CN000 row wins over a legacy DC53 row on the same lane, and intermodal keeps its real MINIMUM CHARGE on 401+
  mile bands (truck zeroes it).
- **build_rates.py** tags every row whose equipment matches `^\d\dCN\d{3}` as mode `"INTERMODAL"`. The rows move
  out of TRUCK, they do not disappear (total rows = truck + intermodal + rail + B-Train). The build prints the
  intermodal row count and origins; `raven_gap_report.py` still counts only TRUCK origins.
- **index.html** matches intermodal rows with the same logic as Truck (origin/destination score, mileage band,
  Google miles, catch-all $/mi with minimum). The origin list is every origin with its own container lane plus every
  US mill covered by a state-level or US-wide container catch-all. The selected mill is kept when switching
  Truck / Rail / Intermodal (same alias map).
- **Fuel:** intermodal fuel = truck DOE fuel $/mi x `im_fuel_ratio` (0.667), rounded to the cent, x Google
  miles. At DOE $5.015 that is $0.63 x 0.667 = **$0.42/mi** (was the truck $0.63/mi before 2026-12-15). The ratio is
  stored in `fuel_doe.json` and copied into the `fsc` block of rates.json (`fsc.im_fuel_ratio`, plus
  `fsc.im_fuel_per_mile` for reference) by `fuel_doe.py` and `build_rates.py`, so the weekly DOE refresh moves
  it automatically. If the ratio is missing from rates.json the tool uses 0.667. The result note shows the IM fuel
  rate and the math. The % Adjustment applies to linehaul only.
  The MRSX container rates carry no fuel, and Lowe's actual IM history shows fuel billed on top (avg $0.36-$0.39/mi).
  Drayage and accessorials are NOT in the total. A static benchmark note (Lowe's IM loads, Apr-Nov 2026, from
  `Lowes DC Analysis\Lowes_IM_Historical_Cost_11-09-26.xlsx`) shows avg linehaul / fuel / drayage-accessorials /
  all-in on 8 lanes (Camden, Corrigan, Gurdon, Madison to Beaumont and Stockton CA). Update `IM_BENCH` in
  index.html to refresh it.
- No intermodal rate shows "No intermodal rate for this lane". $/MSF is hidden in this mode (container loads are not
  in the truck loading tables). No competitor (ECA) estimate is shown for intermodal.
- The publish rate check also watches the INTERMODAL series (max drop 25%) and three golden intermodal lanes.

## Regenerating rates.json

Drop the two Excel files alongside `build_rates.py` and run it. The script
forward-fills banded rate continuation rows, normalizes location strings, and
writes `rates.json`.

## Checking rates before publish

`scripts/check_rates.py` compares a new `rates.json.gz` with the last published
file. It fails if a mode's row count drops too far, if a required column is
missing or blank, or if a golden lane's cheapest flat moves too far.
`publish_rates.cmd` runs that check after the new file is copied in and before
`git push`. A failure restores `rates.json.gz` and does not upload. GitHub
Actions runs the same check on every push and pull request.

From this repo:

```
python scripts/check_rates.py
```

Thresholds are in `scripts/rate_check_config.json`.

- `max_drop_pct` is how far TRUCK, RAIL, INTERMODAL, CUSTOMER, and ECA row counts may fall
  versus the last published file. 0.15% of the rail file is about 250 rows.
- `golden_tolerance_pct` is how far a golden lane may move. The lanes and their
  expected flats are in `scripts/golden_lanes.json`.

To accept a real price change, set that lane's `expected_flat` to the new
cheapest flat (same origin, destination, equipment, customer, and currency) and
commit `scripts/golden_lanes.json` with the rate file. The publish script stages
that file and `scripts/rate_check_config.json` along with `rates.json.gz`.

The work PC runs `publish_rates.cmd` from the FREIGHT TOOL folder and publishes
the clone at `%USERPROFILE%\GP-FET-publish`. Keep the PC copy in step with the
one in this repo. If that copy has newer steps, leave them, and keep the
`RATE CHECK` block so it still runs before the push.
