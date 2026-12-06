# Bedside board feed

Every 10 minutes GitHub runs `feed.py`, which writes short tiles to the bedside board's Firebase database:

- your teams (next game, live score, last result, soccer goal scorers), from ESPN's free scoreboard feed
- Australian cricket on match days
- tomorrow's sunrise and rain (Open-Meteo)
- countdowns you add on the phone page
- your streak and a blunt verdict on the last 7 days of non-negotiables

Change the teams in `teams.json`. It needs two repository secrets: `DB_URL` and `BOARD_KEY`
(the same values as the board's secrets.yaml). The key is kept in GitHub's secrets and never
appears in this public code.

The ESPN feed is unofficial: if it changes, the phone page's "Teams and feed status" shows the problem.
