# lottery: the daily numbers email

A 5am ET email, from "nickumia's Picks" <numbers@setsunaya.com>, with NFL and
lottery predictions, then results. Plan and background: issue #180.

The email has two clearly separate parts, then a scoreboard:

1. **Predictions** (dark green band, "Predictions · NFL for Sun, Dec 6 ·
   lottery for tonight"): what we think will happen. NFL games first, then
   tonight's lottery picks.
2. **Results** (grey band, muted cards, "Results · from last night"): what
   already happened. The NFL recap, then last night's winning numbers with
   how our picks matched, best match first.
3. **Scoreboard**: every running record in one place, at the end.

Wording keeps them apart: "Prediction" and "Our pick" only in part 1;
"Result", "Final" and "How we did" only in part 2. A headline of up to 3
lines at the top gives the most useful thing in each part. Each section has
one short "how to read" sentence and ends with a "Next: ..." pointer. The
longer explanations are in the footer, and the email ends with "Made with
love (and math) by nickumia."

| When | Part | Section |
|---|---|---|
| Two days before NFL games, through game day | Predictions | One table per game day: each game's kickoff, Vegas total, our total, our over/under lean and predicted score (best lean first); each starting QB's predicted yards with its range ("250 ±40") and touchdown passes with the chance of 2+; the 3 players per game most likely to score. Sunday's games first go out Friday, Monday's Saturday, Thursday's Tuesday, and are shown again each morning until game day (worked out once and re-sent from the bucket, so the repeats cost no downloads) |
| Mon, Wed, Sat | Predictions | Powerball: our pick for tonight, why each number, hot and overdue white balls, hot red balls |
| Every day | Predictions | Florida evening picks (Fantasy 5, Pick 3, Pick 4), why each number, and the stats (hot lately and overdue; for Pick 3/4, each spot's hot and overdue digit) |
| Morning after a game day | Results | Each final with its total vs. Vegas and our lean (✓/✗; pushes and no-lean games don't count), each QB's predicted vs. actual yards and touchdown passes, the touchdown picks that scored |
| Every day | Results | Last night's winning numbers, one line per game (Powerball the morning after its drawing too), with our pick under it, matches in green |
| Every day | Scoreboard | QBs in range, touchdown picks, QB touchdown passes, over/under leans, and each lottery game's picks vs. what random picks average |

The subject starts with the same tag every day, so it's easy to filter and
search for, and then names what's inside, predictions first, under about 60
characters: `nickumia's Picks · NFL Sun: 12 games · NFL results`,
`nickumia's Picks · Powerball tonight · lottery results`.

If last night's numbers aren't posted by 5am, the email says so instead of
showing an older draw as last night's. Every stat shows its typical value
("a typical number: about 14 times"), so the email can be read without
knowing statistics.

## Our picks

No way of picking beats chance. On every past draw we tested:
- 29 strategies: hot, cold and overdue numbers over many windows, and
  repeating the last draw;
- 84 date, moon and draw-to-draw coincidence checks;
- anniversary numbers;
- 25 million date-and-history formulas, which looked good before 2010 and
  fell to chance after it;
- market, fear-index, recession, mood, election, holiday and news-story
  periods;
- switching each week to whatever had worked lately.

All of it lands on chance (details on issue #180). So the picks
(`luck.py`) are random, with a little logic and a little fun:

- **Powerball, Fantasy 5:** random, seeded by the date ("today's numbers"),
  then filtered to be a pick fewer people play. Powerball needs at least two
  numbers above 31 and Fantasy 5 at least one, since many people play
  birthdays. There are no runs like 7-8-9, not all numbers come from one
  ten, and at most one comes from the last draw or the hot list. It wins
  just as often, but the jackpot is split among winners, so a win is less
  likely to be shared.
- **Pick 3, Pick 4:** random digits that add up to the day of the month
  (for days past 27, Pick 3 adds the day's digits). These games pay fixed
  prizes, so this is just for fun.
- **Every number** comes with its most striking true coincidence from past
  draws. Examples: it came up on this date in 6 of the last 25 years, on
  this date last year, on the last full moon, more often than usual on this
  weekday, or it matches today's date. The notes are picked to vary.

Each pick is saved (`picks/<game>.json` in the bucket) and scored against
the real draw the next morning. The email shows the running average next to
what random picks average: Powerball 0.36 white balls, Fantasy 5 0.69,
Pick 3 0.30 digits, Pick 4 0.40.

`daily.py` builds and sends the email, `layout.py` turns it into HTML and plain
text (tables and inline styles only, since Gmail drops the rest), `sources.py`
downloads the data, `lotto.py` and `nfl.py` do the math, and `luck.py` makes the picks. Standard library
only (plus boto3, which the Lambda runtime includes).

The email is about 70 KB at most (a Monday recapping a full Sunday). Gmail
clips anything over about 102 KB, so each send logs its size.

## Data (all public, no keys)

| What | Where | Notes |
|---|---|---|
| Powerball | NY Open Data `d6yy-54nr` | Same numbers in every state. Each draw is added around 3:40am ET |
| Fantasy 5, Pick 3, Pick 4 | `files.floridalottery.com/exptkt/{ff,p3,p4}.pdf` | Rebuilt nightly around 4am ET (seen 4:03). Read without a PDF library (plain text in ASCII85 + Flate streams). Fantasy 5 rows don't say midday or evening: the evening draw is listed first each date. The server only speaks TLS 1.2 with one old cipher, which `sources.py` allows for that host only |
| NFL games, lines, box scores | ESPN's public site API | `dates=` is Eastern time |
| NFL player stats by game | nflverse `stats_player_week_<season>.csv.gz` | Refreshed daily |

## How the NFL predictions work

- **Starting QB**: whoever started his team's last game.
- **Passing yards**: a small model (`QB_MODEL` in `nfl.py`), a weighted
  sum of the QB's season and last-3 averages, his starts and usual pass
  attempts, what the opponent allows, the league average, and the Vegas
  total, spread and implied team points, plus home field. It's ridge
  regression fitted on every start since 2021 by `fit_qb_model.py` (standard
  library, run by hand once a year; `--test` replays this season). The Vegas
  line matters most: a high total or being favored means more yards. Replayed
  on 2026 weeks 5-14 (each week fitted only on earlier data) its median miss
  was 44 yards against 49 for the old formula, within ±25 28.5% vs 27.3%,
  within ±50 56% vs 51%. About 30 more inputs (rest, prime time, dome, wind,
  cold, QB efficiency and air yards, opponent sacks, team pass rate) didn't
  help, and guessing which side of the number the yards land on was a coin
  flip. Without a Vegas line it falls back to the old formula: 60% season
  average and 40% last 3 games, pulled toward the league average by 3
  games' worth, times how the opponent's pass defense compares with the
  league. The range is a fixed ±25 yards
  (`QB_RANGE`), asked for by the reader. Replayed on 2026 weeks 5-14 (253
  starts) it caught 27%, about 1 in 4; the median miss was 49 yards, and
  ±50 would catch about half. Before Dec 15 the range was ±0.67 of the
  QB's usual swing (about ±40-60), which caught 49%, so the season record
  mixes the two.
- **QB touchdown passes**: the same blend and pull toward the league as the
  yards, times how many touchdown passes the opponent allows, then the
  chance of 2 or more (Poisson).
- **Game total**: each team's points scored and allowed per game, 60%
  season and 40% last 3 games, pulled toward the league average by 3 games.
  Each side scores league average x its offense x the other side's defense,
  plus 1 point for the home team. Final scores of every earlier week are
  cached in the bucket (`nfl/scores/<season>.json`), so a run fetches only
  the missing weeks. We lean over or under only when our total is 1.5+
  points from Vegas's; otherwise "No lean".
- **Touchdowns**: each player's touchdowns per game, blended with his share
  of the team's carries and targets over the last 4 games, scaled by the
  points Vegas expects his team to score, then turned into a chance of at
  least one touchdown.
- Replayed over 2026 weeks 5-13 (each week guessed only from the weeks
  before it, no Vegas lines): 46% of QBs landed inside the old range, with an
  average miss of 58 yards. Touchdown chances ran about 12% high, so they are
  scaled by `TD_CALIBRATION = 0.85`. After that, the picks were expected to
  produce 165.6 scorers and 163 scored. That was tuned on the same weeks, so
  the season record in the email is the real test.
- **Game totals, replayed the same way** (129 games, closing lines from
  ESPN): the leans were right 50 of 102 times (49%), with 27 games under
  the 1.5-point gap. That's a coin flip; betting them at standard odds
  needs 52.4%. Bigger gaps didn't help (3-5 points: 52%, 5+: 52%). Our
  totals missed the real score by 11.1 points on average, Vegas's by 10.4.
  So the leans are for fun, like the lottery picks, and the email says so.
  In December they lean "over" a lot because Vegas sets lower lines in cold
  weather than the season's scoring suggests.
- **QB touchdown passes, replayed** (224 starts): predicted 344, actual 336;
  2+ touchdown games expected 98, happened 97.

## Cost

Each run takes about 2-3 s once history is saved (measured locally; the
first run reads every PDF in full). It mostly waits on downloads, which run
in parallel. arm64, 256 MB:

| Piece | Use | Cost |
|---|---|---|
| Lambda | about 30 runs x 3 s x 0.25 GB, about 25 GB-s a month (free tier: 400,000) | $0 |
| EventBridge Scheduler | about 30 invocations a month (free tier: 14M) | $0 |
| S3 | under 1 MB, about 300 requests a month | well under $0.01 |
| SES | about 30 emails a month at $0.10 per 1,000 | well under $0.01 |
| CloudWatch Logs | a few KB a day, kept 14 days | $0 |

To keep it there:
- Draw history is saved in S3. Each morning only the first 64 KB of each
  Florida PDF is downloaded and only new Powerball draws are requested.
- The NFL stats file is only read on game days, and only the 14 columns used.
- Nothing runs in a VPC, and there's no Secrets Manager or paid SMS.

## Deploy

Terraform runs in GitHub Actions through `.github/workflows/infra.yml`, which
plans on PRs and applies on main, with state `lottery.tfstate` in the S3 state
bucket (see `infra/README.md`). Setup:

1. Its variables go in the secret `TFVARS_LOTTERY`. AWS access is CI's
   apply role, so there's nothing else to set up.
2. Terraform variable `recipients` (**sensitive**), for example
   `["someone@example.com"]`. You can add your own address to get a copy.
   The stack only looks the zone up and adds its own 3 DKIM records, so it
   doesn't conflict with `infra/site`, which manages the zone itself (see the
   domain migration guide). Mail goes out as `numbers@setsunaya.com`.
3. Optional: Terraform variable `reply_to` (**sensitive**), the address a
   reply goes to; it only reaches the Lambda's environment. Add it to the
   `LOG_MASKS` repository secret too. Optional: `dmarc_rua`, an address for
   DMARC reports. It's published in DNS, so use one meant for reports.
4. If `setsunaya.com` is already an SES identity in this account, import it
   first: `terraform import aws_sesv2_email_identity.domain setsunaya.com`.

After the first apply:

- **Verify each recipient, by hand, not in Terraform.** While the account is
  in the SES sandbox, SES only sends to verified addresses, so until a
  recipient clicks their link the send fails and no email goes out. Run this
  locally (never in CI):
  ```
  aws sesv2 create-email-identity --email-identity '<address>'   # sends the link
  aws sesv2 get-email-identity --email-identity '<address>' \
    --query VerifiedForSendingStatus                              # true once clicked
  ```
  The recipient gets an "Amazon Web Services – Email Address Verification
  Request" email and must click the link once. Warn them so it doesn't look
  like spam. **The link expires after 24 hours.** To send a new one, delete
  the identity and create it again:
  ```
  aws sesv2 delete-email-identity --email-identity '<address>'
  aws sesv2 create-email-identity --email-identity '<address>'
  ```
  Until then, each 5am run sends to everyone verified and fails for the rest
  (logged by a short hash, never the address). Its retry only goes to the
  ones that failed, so nobody gets the same day's email twice. Alternatively,
  request SES production access (SES console →
  Account dashboard), after which any address works and this step goes away.
- **Never make an address part of a Terraform resource.** Resource IDs show
  up in the CI log, which is public, and `sensitive` doesn't hide them. The
  first apply did exactly that with SES recipient identities. The `removed`
  block in `main.tf` keeps them out of state now. As a safety net, put every
  recipient address in the `LOG_MASKS` repository secret (one per line): the
  workflow masks those strings, so a log shows `***` instead. If a log ever
  shows an address anyway, delete it:
  `gh api -X DELETE repos/<owner>/<repo>/actions/runs/<run id>/logs`.
- DKIM for `setsunaya.com` usually verifies within an hour (up to 72 h).

## How it's made trustworthy (and lands in the inbox)

- **Sender name**: "nickumia's Picks" (`sender_name`), the same words as the
  subject's tag (`SUBJECT_TAG` in `daily.py`).
- **DKIM**: 3 CNAME records, so Gmail can check the mail really came from
  setsunaya.com.
- **Custom MAIL FROM** `mail.setsunaya.com` (an MX and an SPF TXT record):
  SPF then matches the From domain, and Gmail stops showing "via
  amazonses.com".
- **DMARC** `_dmarc.setsunaya.com`, `p=quarantine`: tells mail providers to
  send mail that claims to be from setsunaya.com but fails both checks to
  spam, so others can't pass themselves off as the domain. Everything sent
  through SES (these emails and the hello@ forwards) passes. Anything new that
  sends as setsunaya.com has to go through SES too. It's in this stack because
  this is the only thing sending as setsunaya.com; `infra/site` owns the
  zone but has no `_dmarc` record. Move it to `infra/site` if anything else
  starts sending mail from the domain.
- **Reply-To**: a reply reaches a real person, not a no-reply box.

For the recipient, once: add `numbers@setsunaya.com` to contacts, and if the
first email lands in spam, mark it "Not spam". Gmail learns from both.
- Test without waiting for 5am:
  ```
  aws lambda invoke --function-name daily_numbers --cli-binary-format raw-in-base64-out \
    --payload '{"dry_run": true}' /dev/stdout     # builds, sends nothing
  aws lambda invoke --function-name daily_numbers --cli-binary-format raw-in-base64-out \
    --payload '{"force": true}' /dev/stdout       # sends today's email now
  ```

## Sending something by hand

`send-note.sh` invokes the lambda for anything outside the 5am run. It needs
credentials that can invoke it (`AWS_PROFILE=setsuna-lambda`). Notes never
touch the daily "already sent" marker, so the 5am email still goes out.

```
./send-note.sh today                                        # today's email again, to everyone
./send-note.sh note "Text" --subject "NFL picks are back"   # a short email of just the note
./send-note.sh note - --with-today < note.txt               # the note on top of today's email
./send-note.sh note "Text" --dry-run                        # print it, send nothing
```

## Local preview

```
cd infra/lottery
python3 daily.py --date 2026-12-13        # prints the text, writes .dev-data/preview.html
```

Never sends. `.dev-data/` (gitignored) stands in for the bucket, so a preview
of a game day saves guesses that the next day's preview will score.

## Known gaps

- If a starting QB is hurt or benched, the guess still names last game's
  starter. The recap marks him "didn't start" and leaves him out of the record.
- The recap counts rushing and receiving touchdowns only, not returns or
  fumble recoveries.
- If the Lambda fails outright, no email goes out and nothing alerts. Check
  the `/aws/lambda/daily_numbers` logs. A section that fails is listed at the
  bottom of the email instead.
- NFL predictions go out two days early, so injuries, QB changes and
  weather announced after that are missed. That matters most for game
  totals, which Vegas keeps adjusting until kickoff.
- If last night's numbers post after 5am, that morning shows the previous
  draw (labelled as such) and scores the pick the next morning instead.
  If that starts happening (the Florida rebuild might not move with daylight
  saving), set `schedule` to `cron(0 6 * * ? *)` for 6am.
