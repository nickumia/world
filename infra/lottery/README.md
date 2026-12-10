# lottery: the daily numbers email

A 5am ET email with lottery picks and stats and NFL guesses. Plan and background:
issue #180.

| When | Section |
|---|---|
| Every day | Florida evening draws (Fantasy 5, Pick 3, Pick 4): last night's numbers with our pick for them (matches in green), our pick for tonight, and the stats it comes from (hot lately and overdue numbers; for Pick 3/4, the hot and overdue digit in each spot) |
| Mon, Wed, Sat | Powerball: the last drawing with how our pick did, our pick for tonight, hot and overdue white balls, hot red balls |
| Tue, Thu, Sun | Powerball results: last night's numbers and how our pick did |
| Two days before NFL games | Each game: kickoff, Vegas line, each starting QB's passing-yards guess with a range that should catch about half of outcomes, and the 3 players most likely to score a touchdown (Sunday's games go out Friday, Monday's Saturday, Thursday's Tuesday) |
| Morning after a game day | Final scores, every QB's guess vs. what he threw, the touchdown picks that scored, and the season record (QBs inside the range; touchdown picks that scored vs. how many the percentages predicted) |

Dates are spelled out everywhere: the "In today's email" box has one row
per day ("Last night · Monday, Dec 7", "Tonight · Tuesday, Dec 8",
"Thursday, Dec 10 · in 2 days"), and every result and pick carries the same
kind of tag (grey for what happened, green for today, blue for what's coming).
If last night's numbers aren't posted by 5am, the email says so instead of
showing an older draw as last night's.

Each section opens with a "How to read this" line, and every stat shows its
typical value ("a typical number: about 7 times"), so the email can be read
without knowing statistics.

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

The email is about 65 KB at most (the Friday with Sunday's games). Gmail clips anything over
about 102 KB, so each send logs its size.

## Data (all public, no keys)

| What | Where | Notes |
|---|---|---|
| Powerball | NY Open Data `d6yy-54nr` | Same numbers in every state. Each draw is added around 3:40am ET |
| Fantasy 5, Pick 3, Pick 4 | `files.floridalottery.com/exptkt/{ff,p3,p4}.pdf` | Rebuilt nightly around 4am ET (seen 4:03). Read without a PDF library (plain text in ASCII85 + Flate streams). Fantasy 5 rows don't say midday or evening: the evening draw is listed first each date. The server only speaks TLS 1.2 with one old cipher, which `sources.py` allows for that host only |
| NFL games, lines, box scores | ESPN's public site API | `dates=` is Eastern time |
| NFL player stats by game | nflverse `stats_player_week_<season>.csv.gz` | Refreshed daily |

## How the NFL guesses work

- **Starting QB**: whoever started his team's last game.
- **Passing yards**: 60% season average and 40% last 3 games, pulled toward
  the league average by 3 games' worth, times how the opponent's pass
  defense compares with the league. The range is ±0.67 of his usual
  game-to-game swing, about half of outcomes.
- **Touchdowns**: each player's touchdowns per game, blended with his share
  of the team's carries and targets over the last 4 games, scaled by the
  points Vegas expects his team to score, then turned into a chance of at
  least one touchdown.
- Replayed over 2026 weeks 5-13 (each week guessed only from the weeks
  before it, no Vegas lines): 46% of QBs landed inside the range, with an
  average miss of 58 yards. Touchdown chances ran about 12% high, so they are
  scaled by `TD_CALIBRATION = 0.85`. After that, the picks were expected to
  produce 165.6 scorers and 163 scored. That was tuned on the same weeks, so
  the season record in the email is the real test.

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

Terraform runs in Terraform Cloud, workspace **`kamutiv/lottery`**, through
`.github/workflows/infra.yml`, which plans on PRs and applies on main. One-time
setup, before the first PR plan:

1. In TF Cloud, create the workspace `lottery` (CLI-driven) and set its
   Terraform version to **1.17.3**.
2. Attach the "AWS Credentials" variable set. Those keys need SES, Route 53
   (record changes in the `setsunaya.com` zone), EventBridge Scheduler, Lambda,
   IAM, S3 and CloudWatch Logs.
3. Terraform variable `recipients` (HCL, **sensitive**), for example
   `["someone@example.com"]`. You can add your own address to get a copy.
   The stack only looks the zone up and adds its own 3 DKIM records, so it
   doesn't conflict with `infra/site`, which manages the zone itself (see the
   domain migration guide). Mail goes out as `numbers@setsunaya.com`.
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
- Test without waiting for 5am:
  ```
  aws lambda invoke --function-name daily_numbers --cli-binary-format raw-in-base64-out \
    --payload '{"dry_run": true}' /dev/stdout     # builds, sends nothing
  aws lambda invoke --function-name daily_numbers --cli-binary-format raw-in-base64-out \
    --payload '{"force": true}' /dev/stdout       # sends today's email now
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
- NFL guesses go out two days early, so injuries and QB changes announced
  after that are missed.
- If last night's numbers post after 5am, that morning shows the previous
  draw (labelled as such) and scores the pick the next morning instead.
  If that starts happening (the Florida rebuild might not move with daylight
  saving), set `schedule` to `cron(0 6 * * ? *)` for 6am.
