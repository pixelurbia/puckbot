# PuckBot

A Discord bot for NHL fans. Pick the teams your server cares about, and PuckBot posts drawn
game-day graphics, a live game card that updates itself, and alerts for every goal, overtime
and final. It can also tag the people who follow each team.

All data comes from the NHL's public API (`api-web.nhle.com`). You don't need an API key.

## Features

**Alerts for watched teams.** All of these post in one channel you choose:

- **Game-day header.** Each morning, a pregame graphic for every watched team playing that day, with puck drop in each reader's own time zone.
- **Live game card.** Posts at puck drop and edits itself every 30 seconds. It shows the scoreboard, a shots and power-play strip, a shot map, goals, penalties, goalies, three stars and standings.
- **Goal alerts.** A GOAL! banner with the scorer, assists, period, time and the new score. Power-play, shorthanded and empty-net goals get a tag.
- **Overtime.** A *FREE HOCKEY!* banner when a game goes to OT.
- **Final.** The final score, tagging the winning team's followers.

**Followers.** Anyone can `/follow` a team to be tagged on its puck-drop, goal, overtime and final alerts. Adding a team with `/add` also follows it for whoever added it.

**Slash commands**

| Command | Who | What it does |
| --- | --- | --- |
| `/add <team>` | Managers | Add a team to the watch list (and follow it) |
| `/remove <team>` | Managers | Remove a team from the watch list |
| `/teams` | Everyone | Watched teams and how many people follow each |
| `/follow <team>` | Everyone | Get tagged on that team's alerts |
| `/unfollow <team>` | Everyone | Stop getting tagged |
| `/following` | Everyone | The teams you follow |
| `/games <team>` | Everyone | The team's last 5 results and next 5 games |
| `/score <team> [game]` | Everyone | Post a live game card for a team's current, next or recent game |
| `/rank` | Everyone | Standings image for both conferences, with playoff spots |

Team names can be entered as the full name, city, nickname or abbreviation ("Bruins", "Boston", "BOS"), with autocomplete.

"Managers" means the server owner, administrators and one role you choose in the config.

**Make it yours (optional).** Your `config.yaml` can:

- Draw fan art over a team's colour on its banners.
- Replace "GOAL!" with your own headline for a team.

The repo ships without any of this, so every team looks the same until you add some. See [Customizing](#customizing).

## Requirements

- Python 3.10 or newer
- A Discord application with a bot user
- Somewhere to run it all the time: a small Linux VPS, a Raspberry Pi or a home server. It idles around 50 MB of RAM and can reach about 150 MB with several live cards running.

## Setup

### 1. Create the Discord bot

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications), click **New Application** and name it.
2. Open **Bot** and click **Reset Token**. Copy the token; you'll need it in step 3. Keep it secret.
   No privileged intents are needed, so leave them all off.
3. Open **OAuth2 → URL Generator** and select:
   - Scopes: `bot` and `applications.commands`
   - Bot permissions: View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Use External Emojis
4. Open the generated URL and invite the bot to your server.

PuckBot uploads 32 small team-logo emoji (named `nhl_BOS`, `nhl_FLA` and so on) to its own application the first time it starts. They don't use any of your server's emoji slots.

### 2. Install

```bash
git clone https://github.com/pixelurbia/puckbot.git
cd puckbot
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

The repo doesn't include the team logos because they're NHL trademarks. Download them from the NHL's asset server; this only needs to be done once:

```bash
venv/bin/pip install resvg_py
venv/bin/python fetch_logos.py
```

That writes 32 PNGs to `assets/logos/`. You can uninstall `resvg_py` afterwards.

### 3. Configure

```bash
cp .env.example .env
cp config.example.yaml config.yaml
```

- **`.env`**: paste your bot token after `DISCORD_TOKEN=`.
- **`config.yaml`**: fill in your server's IDs. To copy an ID, turn on **Settings → Advanced → Developer Mode** in Discord, then right-click a channel, role or server and choose **Copy ID**.

| Setting | Required | Meaning |
| --- | --- | --- |
| `channel_id` | yes | Channel for alerts, game-day headers and live cards |
| `manager_role_id` | no | Role allowed to `/add` and `/remove` teams. Owner and admins always can. |
| `guild_id` | no | Your server's ID. Only used by `backfill_follows.py`. |
| `timezone` | no | Time zone for the morning post, e.g. `America/Chicago`. Default `America/New_York`. |
| `autopost_hour` | no | Hour (0–23) of the morning post. Default `6`. |
| `team_art`, `goal_headlines` | no | See [Customizing](#customizing) |

`.env`, `config.yaml` and `state.json` are in `.gitignore`, so your token and server details stay out of git.

### 4. Run it

```bash
venv/bin/python bot.py
```

You should see `PuckBot online as ...` followed by `Synced 9 slash command(s)`. New slash commands can take a minute to show up in Discord.

In your server, run `/add` with a team or two and you're set.

### 5. Keep it running (Linux, systemd)

`puckbot.service` runs the bot from `/opt/puckbot` as its own locked-down user, which can only write `state.json`. On a server, do steps 2–4 in `/opt/puckbot` (`sudo git clone https://github.com/pixelurbia/puckbot.git /opt/puckbot`), then:

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin puckbot
sudo touch /opt/puckbot/state.json
sudo chown -R root:puckbot /opt/puckbot
sudo chmod -R g+rX,o-rwx /opt/puckbot
sudo chown puckbot:puckbot /opt/puckbot/state.json
sudo cp /opt/puckbot/puckbot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now puckbot
journalctl -u puckbot -f
```

To install somewhere else, change the paths in `puckbot.service`.

## Customizing

### Team art

Draws a drawing over a team's colour wash on its scoreboard headers and goal banners. A pen or pencil drawing on light paper works best: the paper is removed, and the strokes are tinted in the team's colour and faded toward the middle so the score stays readable.

1. Save the drawing as `assets/art/<ABBR>.jpg` (or `.png`), e.g. `assets/art/BOS.jpg`.
2. Add the team to `config.yaml`:

   ```yaml
   team_art:
     BOS:
       focus: [0.5, 0.3]   # point of the drawing kept in view (fractions of width, height)
       opacity: 0.7
   ```

Files in `assets/art/` are git-ignored, so your art stays private.

### Goal headlines

Replace "GOAL!" on a team's goal banner. Each entry is one line:

```yaml
goal_headlines:
  BOS: ["BRUINS SCORE!"]
```

## Importing followers

Already know who roots for whom? List them in a text file, one person per line:

```
someuser, Bruins
anotherfan, DAL, Wild
```

Set `guild_id` in `config.yaml`, then:

```bash
venv/bin/python backfill_follows.py follows.txt
```

That is a dry run that shows what would change. Each name must match exactly one member's username, display name or nickname; anything else is skipped and reported.

To write the follows, stop the bot first so it doesn't overwrite them:

```bash
sudo systemctl stop puckbot
venv/bin/python backfill_follows.py follows.txt --apply
sudo systemctl start puckbot
```

## How it works

| File | Role |
| --- | --- |
| `bot.py` | Starts the bot and loads the cogs |
| `config.py` | Reads `.env` and `config.yaml` |
| `state.py` | Watched teams, followers and live-card message IDs, saved to `state.json` |
| `nhl.py` | NHL API client |
| `teams.py` | Team names, colours, cities and name matching |
| `graphics.py`, `shotmap.py` | Draw every image with Pillow |
| `cards.py` | Builds Discord messages (Components V2) around the images |
| `cogs/monitor.py` | Polls scores every 30 s during games and posts goal, OT and final alerts |
| `cogs/gamecard.py` | Live game cards, the morning post and puck-drop posts |
| `cogs/subscriptions.py` | `/add`, `/remove`, `/teams`, `/follow`, `/unfollow`, `/following` |
| `cogs/games.py`, `cogs/score.py`, `cogs/rank.py` | `/games`, `/score`, `/rank` |

## Credits

- Game data from the NHL's public web API. PuckBot isn't affiliated with or endorsed by the NHL; team names and logos are trademarks of the NHL and its teams.
- [Barlow Condensed](https://fonts.google.com/specimen/Barlow+Condensed) font by Jeremy Tribby, under the SIL Open Font License (`assets/fonts/OFL.txt`).
- Built with [discord.py](https://github.com/Rapptz/discord.py) and [Pillow](https://python-pillow.org/).
