# Using it

## Weekly routine

1. On Sunday evening, a new issue named "Forecast (date)" opens.
2. Read "Look at these first": at most three days per city, the most important first, each with the question to settle. Then look at the charts and edit the text blocks.
3. Close the issue. A minute or two later, a comment shows one image per city, drawn from the edited text. To change an image, reopen the issue, edit it and close it again.
4. Share the images, or copy the text blocks.

## A forecast on any day

In Actions, forecast, Run workflow:

- **Cities**: names separated by commas, such as `Nice` or `Lyon, Paris`. Empty means every city of `config.toml`. Other cities are looked up by name, and the issue shows which place was found.
- **Use the last saved data**: opens the issue from the latest daily run, today's or yesterday's, without asking the models again. The first line says when the data was saved. If a city is missing from it, the models are asked as usual.

## Editing the text

Keep the shape of each line, with commas between the parts:

```text
Mon 28: 🌦️ 4/9°C, light rain in the morning (2 mm), gusts 40 km/h
```

| To show | Write |
|---|---|
| Coldest and warmest | `4/9°C`: the four temperatures of the day follow |
| Strongest gust | `gusts 40 km/h`: the four values follow |
| What falls | rain, showers, drizzle, sleet, snow, hail, thunderstorms, fog |
| How hard | light, moderate, heavy |
| When | early hours, morning, afternoon, evening, all day |
| Doubt | maybe |
| Nothing | dry |

Anything else is shown as written, on the day or on a separate line. Text on a day gets smaller as it grows, and is cut with "…" after about 160 characters. The draft never predicts hail, thunder or fog, so these are always added by hand.

## Reading the charts

- **Rain timing**: one row per model, one column per 3 hours, darker blue for harder rain, grey without data. The bars on top show the share of votes that see rain at that moment.
- **Every model, each day**: one dot per model, colored by weather service, bigger with more votes. The black line is the draft. A model far from it is named.

Exact numbers are folded below the charts.

## Reading the card

Each day has four columns of 6 hours. The text gives the numbers, the models give their shape over the day.

- **Icon**: what falls comes from the text. A single drop or flake means "maybe" or "at some point". The emoji ⛈️ and ❄️ add thunder and snow to the wet hours, 🌫️ adds fog to the dry ones, and a wet emoji without any word about rain counts as "at some point". Sun and clouds come from the models, unless the emoji of the day is sunnier or greyer than all four columns. A moon replaces the sun when most of the 6 hours are dark.
- **Temperature**: average of the 6 hours, stretched to the coldest and warmest values of the text.
- **Rain**: a line, darker for harder rain, dotted when unsure, flakes for snow.
- **Wind**: strongest gust. The arrow points where the wind blows to: → is a west wind. It is left out when the models disagree.

## Where data is stored

| Path | Content | Written |
|---|---|---|
| `data/raw/<date>.json` | Forecast of every model | Every day |
| `data/charts/<date>-<time>-<city>-rain.png`, `-spread.png` | Charts of the issue | When an issue opens |
| `data/charts/<date>-<time>-<city>-card.png` | Image to share | When the issue is closed |
| `data/final/<date>.json` | Corrected text and its numbers | When the issue is closed |

A second run on the same day replaces the data of the cities it covers and keeps the others.

## Schedule

The time is set in `.github/workflows/forecast.yml`, in UTC. GitHub can start scheduled jobs hours late: planned at 14:23, this one often runs around 20:00.
