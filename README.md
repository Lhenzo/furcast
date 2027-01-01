# Furcast

A weekly weather forecast for Paris, Bruxelles, London, Nice and Toulouse, drafted from 20 weather models and reviewed by a human before it is shared.

<p>
  <img src="data/charts/2026-12-29-1552-London-card.png" width="300" alt="Forecast card for London: icon, temperature, rain and gusts for every 6 hours of 7 days">
  <img src="data/charts/2026-12-29-1551-London-rain.png" width="520" alt="Rain timing chart for London: one row per weather model">
</p>

Weather apps usually show one answer. Furcast compares what the models say, shows where they disagree, and leaves the last word to a person.

## How it works

1. **Every day**, a GitHub Action saves the forecasts of 20 models from [Open-Meteo](https://open-meteo.com/). It can also be started by hand, for any city.
2. **Every Sunday**, it opens an [issue](../../issues?q=label%3Aforecast) with a draft for each city, charts comparing the models, and the few days that need a decision.
3. **The draft is corrected by hand**, directly in the issue.
4. **Closing the issue** draws one image per city, ready to share.
5. **When a dangerous day is ahead**, wind, rain, heat, cold or snow, an alert issue opens for the city on any day of the week. Paris gets all of them. The other cities only get the big ones, and the French ones also the orange and red warnings by Météo-France. One label on it starts a live watch: nearby weather stations, radar, lightning, hail and snow every 15 minutes, with a message ready to share when it gets worse.

A draft line looks like this, and the image is drawn from it:

```text
Fri 1: 🌧️ 1/4°C, moderate rain in the morning and afternoon (11 mm), gusts 49 km/h
```

## Documentation

- [Using it](docs/usage.md): the weekly routine, what can be edited, how to read the charts and the card.
- [Method](docs/method.md): how 20 models become one draft, the known limits, and the sources.

## Run it for other cities

Fork the repository, enable workflows in the Actions tab, and list the cities in `config.toml`. No API key is needed. The signature on the card is at the end of `cards.py`.

To try it locally, with Python 3.11 or later (the alerts and the live watch also need the GitHub command line, `gh`):

```bash
pip install matplotlib
python3 forecast.py draft charts
```

The draft is written to `draft.md` and the charts to `data/charts`. Without `charts`, matplotlib is not needed.

| File | Role |
|---|---|
| `forecast.py` | Fetches the models, writes the draft, reads the corrected text back |
| `charts.py` | Charts comparing the models |
| `cards.py` | Image for each city |
| `alert.py` | Writes the alert issues |
| `watch.py` | Follows a storm live, on demand |
| `config.toml` | Cities, models and their votes, limits of the alerts |
| `test_forecast.py`, `test_watch.py` | Checks, run before every forecast and every watch |
| `.github/workflows/forecast.yml`, `watch.yml` | Schedule and automation |

## Next steps

- Thunderstorms, hail and fog in the draft and the alerts.
- A scorecard comparing each model, and the reviewed forecast, with the weather that actually came.

## Credits

Weather data by [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0, free for non-commercial use. UK Met Office data is CC BY-SA 4.0. French warnings by [Météo-France](https://vigilance.meteofrance.fr/fr), Licence Ouverte 2.0.

Live watch: radar by EUMETNET OPERA, CC BY 4.0, processed. Lightning contains modified EUMETSAT Meteosat data. Weather stations of the national weather services from [EUMETNET](https://api.meteogate.eu/), CC BY 4.0. Airport reports from [aviationweather.gov](https://aviationweather.gov/).

This is a personal project, not an official warning service.
