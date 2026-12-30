# Where Fitness's steps come from

The starting activities and the library (`fitness_starters` and
`fitness_library` in `infra/lifegrowth/lambda_function.py`), checked in
December 2026. They're starting points: everyone can edit their own.
General information, not medical or coaching advice.

## Moving up

- **Bodyweight exercises: 3 sets of 8.** The r/bodyweightfitness
  [Recommended Routine](https://redditbwf.github.io/wiki/recommended_routine.html)
  says to do the hardest version you can for 3 sets of 5 to 8, and move on at
  3 sets of 8 with good form. Holds move on at 30 seconds for all 3 sets.
- **Gripper: 3 sets of 12.** [IronMind](https://ironmind.com/product-info/ironmind-grip-tools/hand-grippers-training-faq/)
  says to start on the next gripper at 10 to 12 full reps in a row.
- **Calf raises: 3 sets of 15.** Our choice: 8 is too few for calves.
- **Shadowboxing: every round of the step**, in one session logged at that
  step. The page checks the rounds, not the rest: that's shown on the
  timeline, and form is for the person to judge.
- **3 clean reps to count as your level.** Our choice, so one shaky rep
  doesn't set it.

## Steps

Steps go up by weight: none moves less than the one before it. Diamond
push-ups, wide rows and the leg raises move the same as the step before, in a
harder position. Assisted versions and parts of a lift have no number.

| Activity | Based on |
|---|---|
| Push-ups | The routine's order ([as listed here](https://www.liftosaur.com/programs/recommended-routine)). Measured load agrees: hands raised 30 cm carries 55% of body weight, standard 64%, feet raised 70 to 74% ([Wurm et al.](https://ojs.ub.uni-konstanz.de/cpa/article/view/4457/4146)). Knee push-ups (49%) are left out because incline covers that range. |
| Squats | The routine's order, up to the Bulgarian split squat and the shrimp squat. "Pistol to a chair" fills the big gap between them, as [pistol guides](https://barbend.com/pistol-squat-progression-for-beginners/) suggest. |
| Gripper | [Captains of Crush ratings](https://www.roguefitness.com/captains-of-crush-grippers). The pounds in the names are IronMind's ratings, not the force to close one: see [Weight moved](#weight-moved). |
| Pull-ups, rows, dips, hip hinges | The routine's order, except that Nordic curls are their own activity, since their weight doesn't compare with a deadlift's. Dips leave out the support hold, which is timed. Weighted steps at the end are ours. |
| Leg raises | Convict Conditioning's first and last steps (knee tucks, hanging straight leg raises); the one between is ours. |
| Calf raises | Ours: both legs, one leg, then weight. |
| Shadowboxing | More rounds, then less rest, as below. Starts from the usual 4 rounds with 1:00 of rest; the order after that is ours. |
| Swimming, plank | No steps. Endurance only. |

The routine's own step pages weren't readable, so its order comes from one
other site that lists it.

## Shadowboxing steps

| Step | Rounds | Rest |
|---|---|---|
| 1 to 3 | 4, 5, then 6 × 3:00 | 60 seconds |
| 4 | 6 × 3:00 | 45 seconds |
| 5 | 6 × 3:00 | 30 seconds |
| 6 | 6 × 3:00, faster and harder | 30 seconds |

The drills are rounds within every session, not steps, so they're the
activity's note: footwork, straight punches, combos, then flow for every extra
round. Punches go by number: 1 is the jab, 2 the cross, 3 the lead hook and 4
the rear uppercut.

| Round | What to drill |
|---|---|
| Footwork | Hold your guard and step forward, back, left and right without crossing your feet |
| Straight punches | 1, then 1-2, then 1-1-2, at half speed. Hands come back to your cheeks |
| Combos | 1-2-3 and 1-2-4, slowly, feeling each punch load the next, then 1-2-3-2 and 1-2-4-3 |
| Flow | Any of the four punches, strung together at a steady rhythm, to a song |

Files saved with the old steps (the drills, before December 30, 2026) are
updated when they're read: what was logged moves to step 1. Steps someone
changed are left alone.

## Endurance goals

What fills the shade, not a standard anyone has to meet. Real norms vary a
lot by age and sex.

| Activity | Goal | Why |
|---|---|---|
| Push-ups | 40 | "Excellent" is above 47 for men and 32 for women in their 20s ([Topend Sports](https://www.topendsports.com/testing/tests/push-up.htm)) |
| Squats | 50 | Top band for men 18 to 25 starts above 49 ([ACE](https://www.Acefitness.Org/images/webcontent/assets/certification/ace-answers/forms/pt/37_Bodyweight_Squat_Assessment_Protocol.pdf)) |
| Gripper | 25 | IronMind: most people need 20 to 25 reps before they can close the next one |
| Calf raises | 25 | Median for adults is about 24 on one leg ([study](https://pubmed.ncbi.nlm.nih.gov/28886865/)) |
| Plank | 2:00 | Median for ages 18 to 25 is 1:35 (women) to 1:50 (men) ([study](https://digitalcommons.wku.edu/ijesab/vol8/iss2/14)) |
| Shadowboxing | 18:00 | Six 3-minute rounds; [four is a common start](https://www.artofmanliness.com/strength/fitness/how-to-shadow-box-like-a-champ/) |
| Swimming, pull-ups, rows, dips, hinges, leg raises | | Ours, not researched |

## Weight moved

This is what shades the body in Strength: the lightest shade is next to
nothing and the darkest is 200% of body weight. That's our choice, to leave room for added
weight. The weight itself has no limit. Without a body weight, grippers are shaded as if
the person weighs 150 lb.

It's the most an area has moved for 3 or more clean reps, in the person's own
sets since their last strength baseline. It uses their weight as it is now,
if they gave one; otherwise it stays a percentage. The numbers are in
`FITNESS_LOADS`, next to the steps.

| Version | Share of body weight | From |
|---|---|---|
| Push-ups: incline, standard, decline | 41, 64, 74% | Measured, with hands or feet on a 61 cm box ([Wurm et al.](https://ojs.ub.uni-konstanz.de/cpa/article/view/4457/4146)) |
| Diamond and weighted push-ups | 64%, plus any added pounds | Taken as the same as standard |
| Decline with added pounds | 74%, plus the pounds | As decline |
| Wall push-ups | 20% | Estimate: a standard push-up at a steep lean |
| Rows: vertical, incline, horizontal, wide | 20, 40, 60, 60% | Estimate. Suspension rows with the straps vertical are reported at 50% with straight arms and 75% bent; the easier ones are scaled down for the lean |
| Pull-ups and dips | 95% | Estimate: everything but the forearms |
| Leg raises | 30% | Estimate: both legs |
| Gripper | See below | Measured, then adjusted for a normal hold |
| Assisted versions, hangs, scapular pull-ups, negatives | None shown | The help varies, or it's only part of the lift |

A gripper's rating isn't what your hand moves. We show about what a normal
hold takes to close it, worked out in two parts:

- **Measured, near the end of the handle** (RGC, Cannon PowerWorks' method):
  from their [ratings data](https://cannonpowerworks.com/pages/grip-strength-ratings-data),
  as [listed on Wikipedia](https://en.wikipedia.org/wiki/Captains_of_Crush_Grippers)
  in January 2026.
- **Times 1.5 for where a hand sits:** our estimate. In the maker's kind of hold
  ([Rogue's photo](https://www.roguefitness.com/captains-of-crush-grippers), all four
  fingers on the handle), the fingers are 38, 57, 74 and 89% of the way from the
  spring to the end. They share a grip at about 25, 35, 25 and 14%, index to
  little ([study](https://pmc.ncbi.nlm.nih.gov/articles/PMC2851460)), so the push is
  centered about 61% of the way down, and closer to the spring takes more force.
  Other studies' shares give 1.3 to 1.7.

Rounded to the nearest 5 lb. Hands and grippers vary. One that isn't listed counts as
80% of its rating.

| Gripper | Rated | Measured near the end | Normal hold |
|---|---|---|---|
| Guide | 60 lb | 27 lb | 40 lb |
| Sport | 80 lb | 37 lb | 55 lb |
| Trainer | 100 lb | 54 lb | 80 lb |
| No. 0.5 | 120 lb | 66 lb | 100 lb |
| No. 1 | 140 lb | 75 lb | 115 lb |
| No. 1.5 | 167.5 lb | 85 lb | 130 lb |
| No. 2 | 195 lb | 103 lb | 155 lb |
| No. 2.5 | 237.5 lb | 125 lb | 190 lb |
| No. 3 | 280 lb | 148 lb | 220 lb |

Leg exercises count the weight on each working leg, so two legs and one leg
compare fairly. Added pounds are shared the same way.

| Version | On each leg | From |
|---|---|---|
| Full squat, Nordic curl | 45% | Estimate: half of everything above the knees |
| Split squat | 65% | Estimate: the back leg takes 25 to 45% in a front lunge ([Arakawa et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC12408075)) |
| Bulgarian split squat | 80% | The front leg takes 84% of the total force, measured with weights ([Helme et al.](https://pubmed.ncbi.nlm.nih.gov/32796420/)), less the shin and foot |
| Pistol and shrimp squats | 95% | Estimate: everything but the standing lower leg |
| Deadlift: two legs, one leg | 35, 85% | Estimate: the upper body, plus the free leg |
| Calf raises: both legs, one leg | 50, 95% | Estimate |

The estimates come from the usual textbook weights of body parts, rounded to
the nearest 5%. We couldn't open a published table to check them against.

## Is there an official source?

For how to train, yes. For which push-up comes after which, we didn't find
one, so these steps stay easy to change.

| Source | Good for | Not for |
|---|---|---|
| [World Health Organization](https://who.int/initiatives/behealthy/physical-activity) | How much activity: strength work for the major muscle groups 2 or more days a week | Exercises or levels |
| [American College of Sports Medicine](https://acsm.org/resistance-training-guidelines-update/) | How strength training works. Its 2026 position stand draws on 137 reviews | A list of bodyweight steps |
| [Compendium of Physical Activities](https://pacompendium.com/) | Energy cost of activities, if Fitness ever estimates calories | Strength |
| r/bodyweightfitness, Convict Conditioning | Ordered bodyweight steps | They're community and book knowledge, not research |
| IronMind | Its own grippers | Anything else |
