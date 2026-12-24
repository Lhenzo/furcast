# Weather forecast drafts

Fetches 20 weather models for Paris, Bruxelles, London and Nice, drafts a 7-day WhatsApp message per city, and opens it as a GitHub issue with charts and every model's numbers. You correct it and close the issue, which gives you one image per city for WhatsApp.

## Each week

1. Sunday evening, GitHub notifies you of a new issue "Forecast (date)". For any other day: Actions, forecast, Run workflow. To get only some cities, type them there, separated by commas: `Nice` or `Lyon, Paris`. A city missing from `config.toml` is looked up by name, and the issue shows which place was found. Tick "Use the last saved data" to open the issue from the latest daily run, today's or yesterday's: the first line says when it was saved. If a city is missing there, the models are asked as usual.
2. Read "Look at these first", look at the charts, and edit the text blocks.
3. Close the issue. A minute or two later, a comment gives one image per city, drawn from your text. Reopen, edit and close again to change it.
4. Send each image to its WhatsApp group, or paste the text block instead.

## Where data is stored

GitHub's machine is wiped after each run, so `save.sh` stores results in this repository:

| Path | Content | When |
|---|---|---|
| `data/raw/<date>.json` | Every model's forecast, with rain per hour and per 3 hours, about 88 KB a day | Daily |
| `data/charts/<date>-<time>-<city>-rain.png`, `-spread.png` | The two charts of each city, about 260 KB per issue | When an issue opens |
| `data/charts/<date>-<time>-<city>-card.png` | The image for WhatsApp | When you close the issue |
| `data/final/<date>.json` | Your edited message, its numbers, and when and how hard it rains | When you close the issue |

## Change it

- Cities, models, votes and notes: `config.toml`.
- Schedule: `.github/workflows/forecast.yml` (UTC). GitHub often starts it hours late: planned at 14:23, it ran around 20:00 in the first days.
- Try it locally: `python3 forecast.py draft`, then open `draft.md`. Add `charts` at the end to draw the charts too (`pip install matplotlib`); they land in `data/charts`.

## Reading the charts

- **Rain timing**: one row per model, one column per 3 hours, darker blue for harder rain, grey where the model has no data. The bars on top show how many votes see rain at that moment.
- **Every model, each day**: one dot per model, colored by weather service, bigger when it has more votes. The black line is the draft. A model far from the draft is named.

Exact numbers are folded below the charts.

## Reading the card

Weather, temperature, rain and gusts share one axis: four columns of 6 hours, with your words on the left. The models give the shape of the day, your text gives the numbers: the coldest, warmest and strongest values on the card are always the ones you wrote.

The small arrow points where the wind blows to: → is a west wind. It is the direction of the strongest gust of those 6 hours, and it is left out when the models disagree.

## The image for WhatsApp

Temperature and rain share one 0 to 24h axis, 6 hours per column. The models give the shape of each day, and your text gives its coldest and warmest values: change `4/9°C` and the four numbers follow.

Each column has its own icon:

- **What falls** comes from your words: rain, showers, drizzle, sleet, snow, hail, thunderstorms, fog, with the part of the day you name. A single drop or flake means "maybe" or "at some point". The emoji ⛈️ and ❄️ add thunder and snow to the wet parts, and 🌫️ adds fog to the dry ones. A wet emoji without any word about rain counts as "at some point".
- **Sun, clouds or grey** comes from the models. If you change the day's emoji to one sunnier or greyer than all four columns, they follow you.
- **A moon** replaces the sun when most of the 6 hours are dark.

The draft itself never predicts hail, thunder or fog: add them yourself. Your words get smaller when you write more, and are cut with "…" after about 160 characters.

## How the draft is made

Each number is a weighted median of the models. Votes depend on how far ahead the day is: fine models (AROME, ICON-D2, UKV) lead for today and tomorrow, ECMWF leads later. ❓ means 30 to 70% of votes see at least 1 mm of rain. 🌙 means rain is likely overnight but midnight splits it, so each day alone looks unsure.

Rain is described from the models that see at least 1 mm that day:

- **When**: early hours (0 to 6), morning (6 to 12), afternoon (12 to 18), evening (18 to 24). A part is named when at least half of their votes put 0.5 mm or more there. "At some point" means they agree on rain but not on when.
- **How hard**: the wettest hour. Light is under 1 mm, moderate 1 to 4, heavy 4 or more. Both limits are choices, since agencies disagree: "heavy" starts at [1 mm per hour for Yr](https://hjelp.yr.no/hc/en-us/articles/115003696813-What-does-light-and-heavy-rain-mean) and [7.6 for the American Meteorological Society](https://glossary.ametsoc.org/w/index.php?curid=4721). Change both at the top of `forecast.py`.
- **Maybe**: 30 to 70% of votes see rain, and the text says what it looks like if it comes. Under 30%, the day is "dry".

Models average rain over their grid, and several give only 3 or 6-hour steps later in the week, so real showers can be shorter and harder than the text says.

## Sources for model notes

- AROME against ECMWF and ARPEGE: [Météo-France report, 2021](https://www.ecmwf.int/sites/default/files/elibrary/2021/81243-application-and-verification-ecmwf-products-2021-france_0.pdf). AROME "performs always better" than ECMWF HRES on a score combining gusts above 40 km/h and 6-hour rain. It covers France and is several years old.
- ECMWF rain at a single point: [ECMWF user guide](https://confluence.ecmwf.int/x/9ZQlK).
- ECMWF short-range rain and AIFS rain: [ECMWF Newsletter 187](https://www.ecmwf.int/en/newsletter/187/news/forecast-performance-2025).
- ICON gusts and rain: DWD (2024) and COSMO (2019) slides, read only as search extracts, so weaker evidence.
- Notes marked "yours" come from the forecaster's experience, "general" ones follow from mesh or model type. The scorecard will test both.

Weather data by [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0, free for non-commercial use. UK Met Office data is CC BY-SA 4.0.
