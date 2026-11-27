# Daily-SAT-Prep

Daily Digital SAT practice for D: 20 Math + 20 Reading & Writing questions a day, with hints,
timing, auto-grading, worked explanations that unlock after "Check my work", and tips of the day.

## How the daily loop works
1. D finishes the set and taps **Email my results**. The email (to his parent) ends with a
   `CODE[...]` line that records every answer: right / wrong / skipped, and whether he opened the hint.
2. Each afternoon a scheduled task reads that email, scores each section and moves its level,
   plans the next set (more questions on weak domains, fresh questions on missed skills),
   builds and tests the page, publishes it here and emails D the link with the day's tips.
3. One set at a time: if no results came in, no new set is published; D gets a short reminder instead.

## Levels (one for Math, one for Reading & Writing)
| Level | Name | Easy / Medium / Hard (of 20) |
|---|---|---|
| 1 | Foundation | 10 / 8 / 2 |
| 2 | Building | 8 / 8 / 4 |
| 3 | Core | 6 / 8 / 6 |
| 4 | Advanced | 4 / 8 / 8 |
| 5 | Top | 2 / 6 / 12 |

Levelling score = right answers / questions in the section; a right answer after opening the hint
counts half, a skip counts zero. **Up** one level at 85%+, or 75%+ on two sets in a row at the
same level. **Down** one level under 50%, or under 60% on two sets in a row. Otherwise stay.

## Files
- `YYYY-MM-DD.html` — one page per day; `index.html` lists them, newest first.
- `_template.html` — the page; each day replaces only the block between `BEGIN DAILY DATA` and `END DAILY DATA`.
- `tools/sat.py` — reads results, applies the level rule, plans, builds, checks and writes the emails
  (`python3 tools/sat.py -h`).
- `status.json` — when the daily task last ran. Scores are never stored here (this repo is public).
