# Using it

## Weekly routine

1. On Sunday evening, a new issue named "Forecast (date)" opens.
2. Read "Look at these first": at most three days per city, the most important first, each with the question to settle. Then look at the charts and edit the text blocks.
3. Close the issue. A minute or two later, a comment shows one image per city, drawn from the edited text. To change an image, reopen the issue, edit it and close it again.
4. Share the images, or copy the text blocks.

## A forecast on any day

In Actions, forecast, Run workflow:

- **Cities**: names separated by commas, such as `Nice` or `Lyon, Paris`. Empty means every city of `config.toml`. Other cities are looked up by name, and the issue shows which place was found.
- **Days shown**: before 18:00, the rest of today, from the hour of the run to midnight, then the next 6 days. From 18:00 on, the next 7 days. The hour is the one of the city. The issue of Sunday, opened by the daily run, always shows 7 whole days from Monday.
- **Use the last saved data**: opens the issue from the last run, of today or yesterday, without asking the models again. The first line says when the data was saved. If a city is missing from it, the models are asked as usual.

## Alerts

After each run, daily or started by hand, an issue labelled `alert` opens for each city with a dangerous day ahead. It starts with links to check at a glance and the numbers that matter, then gives the hours at risk, what the last final said, the official warning where it can be read (France), and a short text ready to share.

| | Paris (`focus = true`) | Other cities |
|---|---|---|
| Wind | from 70 km/h | from 90 km/h |
| Snow | from 1 cm | from 5 cm |
| Heat | from 34°C | from 38°C |
| Cold | from -5°C | from -5°C |
| Heavy rain | from 30 mm in a day or 10 mm in an hour | never |
| Orange or red warning by Météo-France | yes | yes, rain included (French cities) |

Other cities follow the rules of Paris when their name is typed in Run workflow, or while their alert is open. What opens no alert still comes first in the weekly issue.

- One alert issue per city. It is rewritten after each run, so copy the text rather than editing it there.
- A comment is added when a day appears, gets worse, or gets better.
- Closing it silences it, until something gets worse, or until a run is started by hand with the name of a city still in danger.
- A city outside `config.toml` gets its alert when its name is typed in Run workflow. Daily runs do not cover it: run it again to update it.
- Warnings by Météo-France cover the same day and the next. They are read at each run, so one published in the morning waits for the evening run, unless a run is started by hand.

Limits are in `config.toml`, explained in [Method](method.md#alerts).

## Following a storm live

1. Add the label `watch` to the alert issue, a few hours before the danger. It works from the GitHub app. Without an alert: Actions, watch, Run workflow, with the cities, such as `Toulouse, Lyon`, and the number of hours. Each city gets its own issue and its own watch, even outside `config.toml`. Several watches can run at the same time, one per issue.
2. A comment appears within two minutes and is rewritten every 15 minutes, without a notification: links to check at a glance, one line that sums up, then the details of each danger, the official warning and the next hour. Snow and temperature only appear when they matter.
3. A new comment with a mention comes only when something reaches a level for the first time, 🟠 then 🔴, or comes back after two calm hours. It ends with a message ready to share, made from what was measured and the next hour. Read it before sending: a measure can be up to 100 minutes old, and its time is always written. Older ones are not used.
4. It ends by itself after 11 hours. Closing the issue or removing the label stops it at the next check, within 15 minutes.

| Row | 🟠 | 🔴 |
|---|---|---|
| Measured gusts | first limit of `config.toml`, such as 70 km/h | second limit |
| Heavy rain | 10 km² of heavy echo within 30 km, or the first hourly limit at a station | within 10 km, or the second limit |
| Lightning | within 50 km | within 20 km, or thunderstorm reported by an airport within 25 km |
| Hail | possible: very strong echo within 30 km | reported by an airport within 25 km |
| Snow and ice | snow reported by an airport | heavy snow or freezing rain |
| Heat and cold | first limit of `config.toml` | second limit |
| Official warning (France) | orange | red |

A report from further than 25 km only counts when something confirms it: see [Method](method.md#live-watch). Otherwise the table calls it a one-off, and nobody is mentioned.

"No data" means the source did not answer: it never means that all is calm. If the watch itself breaks, a comment says so.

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

When the first day is not whole, a line such as `Fri 1: from 11:00.` says so. The hidden comments at the end of the issue tell which data it was made from: leave them there.

Anything else is shown as written, on the day or on a separate line. Text on a day gets smaller as it grows, and is cut with "…" after about 160 characters. The draft never predicts hail, thunder or fog, so these are always added by hand.

## Reading the charts

- **Rain timing**: one row per model, one column per 3 hours, darker blue for harder rain, grey without data or when the hours are over. The bars on top show the share of votes that see rain at that moment.
- **Every model, each day**: one dot per model, colored by weather service, bigger with more votes. The black line is the draft. A model far from it is named.

Exact numbers are folded below the charts.

## Reading the card

Each day has four columns of 6 hours. The text gives the numbers, the models give their shape over the day. Columns already over when the forecast was made stay blank.

- **Icon**: what falls comes from the text. A single drop or flake means "maybe" or "at some point". The emoji ⛈️ and ❄️ add thunder and snow to the wet hours, 🌫️ adds fog to the dry ones, and a wet emoji without any word about rain counts as "at some point". Sun and clouds come from the models, unless the emoji of the day is sunnier or greyer than all four columns. A moon replaces the sun when most of the 6 hours are dark.
- **Temperature**: average of the 6 hours, stretched to the coldest and warmest values of the text.
- **Rain**: a line, darker for harder rain, dotted when unsure, flakes for snow.
- **Wind**: strongest gust. The arrow points where the wind blows to: → is a west wind. It is left out when the models disagree.

## Where data is stored

| Path | Content | Written |
|---|---|---|
| `data/raw/<date>T<time>Z.json` | Forecast of every model and the draft made from it, one file per run, named in UTC. Before 30 December 2026: one file per day | At each run, daily or by hand |
| `data/charts/<date>-<time>-<city>-rain.png`, `-spread.png` | Charts of the issue | When an issue opens |
| `data/charts/<date>-<time>-<city>-card.png` | Image to share | When the issue is closed |
| `data/final/<date>.json` | Corrected text and its numbers, the draft it started from, and the run used | When the issue is closed |

If one city cannot be fetched, the others are saved, the issue names the missing one, and GitHub reports the run as failed.

## Too many requests

Open-Meteo allows 10,000 calls a day, 5,000 an hour and 600 a minute for each internet address. Furcast needs 28 per city, so it stays far below. But GitHub's machines share their addresses with other people, who can use up the quota. A run that gets no data at all starts again by itself on another machine, up to three times in total. The first run stays marked as failed.

## Schedule

The time is set in `.github/workflows/forecast.yml`, in UTC. GitHub can start scheduled jobs hours late: planned at 14:23, this one often runs around 20:00.
