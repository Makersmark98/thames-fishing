# Thames Fishing

Free fishing, diving, swim-stop and surf forecast for Thames & the Coromandel, with a trip planner. Install from the browser: Add to Home Screen.

## How it stays up to date

`.github/workflows/update.yml` runs at about 4am and 2pm NZ time. It runs `scripts/update.py`, which pulls the Open-Meteo forecast (ECMWF weather and marine) and the LINZ Auckland tide tables, scores every spot, and commits `data.json`. The app loads `data.json` when it opens and falls back to its built-in forecast when offline.

To force an update: Actions tab → **Update forecast** → **Run workflow**.

## Data

Not for navigation. Map data © OpenStreetMap contributors. Forecasts: Open-Meteo.com (CC BY 4.0). Tide predictions: Toitū Te Whenua LINZ (CC BY 4.0), converted to Thames with the LINZ secondary-port table. Ramp locations are approximate.
