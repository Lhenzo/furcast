# Method

## One number from 20 models

Each number is a weighted median of the models. Votes depend on how far ahead the day is: fine models (AROME, ICON-D2, UKV) lead for today and tomorrow, ECMWF leads later. ❓ means 30 to 70% of votes see at least 1 mm of rain. 🌙 means rain is likely overnight but midnight splits it, so each day alone looks unsure.

A median is used rather than an average, so that one model far from the others cannot move the draft. Models of the same family tend to be wrong together, so they share votes. The votes are in `config.toml`: they are a starting guess, to be tuned once the scorecard exists.

## Rain in words

Rain is described from the models that see at least 1 mm that day:

- **When**: early hours (0 to 6), morning (6 to 12), afternoon (12 to 18), evening (18 to 24). A part is named when at least half of their votes put 0.5 mm or more there. "At some point" means they agree on rain but not on when.
- **How hard**: the wettest hour. Light is under 1 mm, moderate 1 to 4, heavy 4 or more. Both limits are choices, since agencies disagree: "heavy" starts at [1 mm per hour for Yr](https://hjelp.yr.no/hc/en-us/articles/115003696813-What-does-light-and-heavy-rain-mean) and [7.6 for the American Meteorological Society](https://glossary.ametsoc.org/w/index.php?curid=4721). Both are set at the top of `forecast.py`.
- **Maybe**: 30 to 70% of votes see rain, and the text says what it looks like if it comes. Under 30%, the day is "dry".

Models average rain over their grid, and several give only 3 or 6-hour steps later in the week, so real showers can be shorter and harder than the text says.

## Look at these first

At most three days per city, one line each. Dangerous days come first (see [Alerts](#alerts)), then doubts ranked by how much the answer changes the forecast:

- **Rain or dry?** 30 to 70% of votes see rain, or on the first two days the fine and coarse models disagree. More important from 5 mm.
- **How windy?** The middle 70% of votes are at least 20 km/h apart and reach 50 km/h or more.
- **How warm?** The middle 70% of votes are at least 4°C apart.

Only the middle of the votes counts, because with 20 models there is nearly always one far from the others late in the week. The remaining unsure days are only named.

## Alerts

Each hazard has two limits in `config.toml`. A day raises an alert when the median of the models reaches the first limit, or when at least 30% of votes reach the second: a storm is worth announcing before most models agree on it. Level 2 means the median itself reaches the second limit. At least three models must cover the day.

"Most dangerous from 10:00 to 20:00" goes from the first to the last hour when 30% of votes reach the first limit. It can hold a calmer moment, when models see several waves.

Only Paris, marked `focus = true`, gets an alert for every dangerous day. In the other cities, an alert opens for big events: level 2, or -5°C for cold, and never for rain. 30% of the votes is not enough there.

An orange or red warning by Météo-France opens an alert in any French city followed, whatever the models say, heavy rain included: the official service decides on safety. Avalanches are left out, since they concern the mountains of the department. Warnings are by department, so a city can be quiet inside an orange one. Bruxelles and London have no official source that is read, only a link.

Until 18:00 in Paris, an alert covers what is left of today, from the hour of the run. Later, it starts tomorrow, and a danger already announced for today stays until midnight.

The limits are starting guesses, the same for all cities. Dangerous days also come first in "Look at these first", in every city.

Thunderstorms, hail and fog are not in the alerts yet: many models never report them. An orange or red thunderstorm warning by Météo-France does open one.

## Live watch

- **Reference station.** The nearest official weather station with gusts: Montsouris for Paris (4 km from the center), Uccle for Bruxelles (6 km), Kew Gardens for London (12 km), the airport for Nice and Blagnac for Toulouse. In France and the United Kingdom they publish the strongest gust of each hour. Airports within about 40 km add a report every 30 minutes, and replace the stations when they do not answer, when they are more than 100 minutes late, or outside Europe. Airports leave the gust out when it is close to the mean wind, which is then used.
- **Peaks further out.** Within 25 km, every report counts. Beyond, it counts when it belongs to a real event: an orange or red official warning for it, an alert that expects it that day, or a second source that says the same (another place, the radar or the satellite). On 1 January 2027, the 102 km/h at Melun, 36 km from Paris, counted under these rules.
- **Increasing or easing** compares the reference with itself an hour before, from a gap of 10 km/h.
- **Rain** comes from the European radar composite, every 5 minutes, 1 km cells. An echo counts as heavy from 45 dBZ, or 52 below 15°C, where melting snow makes plain rain look heavy. At least 10 cells are needed, because single ones are often false echoes. Both limits are starting guesses. The millimetres measured in an hour at the stations nearby are added.
- **Lightning** is seen from space, in 2 km pixels, about 15 minutes late. The position can be off by some 10 km at these latitudes, since the satellite sees the top of the cloud at an angle.
- **Hail** is not measured by any open source in real time. "Possible" means a radar echo of 55 dBZ or more over at least 5 km². Only an airport report confirms it.
- **Snow** is reported by airports as falling or not. Its depth is not measured.
- **Next hour** comes from AROME, in steps of 15 minutes. It can be wrong by more than half an hour for the start of the rain.

Every 15 minutes, a watch makes about ten small requests to these services. It runs on demand and for a limited time, because GitHub Actions is not made for permanent monitoring. Keraunos and Blitzortung are linked and not read: their terms exclude it.

## Sources for model notes

- AROME against ECMWF and ARPEGE: [Météo-France report, 2021](https://www.ecmwf.int/sites/default/files/elibrary/2021/81243-application-and-verification-ecmwf-products-2021-france_0.pdf). AROME "performs always better" than ECMWF HRES on a score combining gusts above 40 km/h and 6-hour rain. It covers France and is several years old.
- ECMWF rain at a single point: [ECMWF user guide](https://confluence.ecmwf.int/x/9ZQlK).
- ECMWF short-range rain and AIFS rain: [ECMWF Newsletter 187](https://www.ecmwf.int/en/newsletter/187/news/forecast-performance-2025).
- ICON gusts and rain: DWD (2024) and COSMO (2019) slides, read only as search extracts, so weaker evidence.
- In the model guide, "experience" marks my own observations and "general" what follows from the mesh or type of a model. Neither has been checked yet.
