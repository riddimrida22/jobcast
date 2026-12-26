# JobBreak funnel: the locked spec

Set by Bertrand on 29 Nov 2026. This is the shape of the site. Build to it, test against it, and do not add,
move or remove a screen or a block without his yes typed in chat. If a change seems useful and is not
in here, propose it first; do not ship it and explain afterwards.

His words: "scare them, develop fomo, pay, then get personalized plan, then optional extra details for
the geeks like me"; "no free data before paywall except to titillate and induce fomo or rubbernecking";
"remember no scrolling"; "use tabs instead of scrolling"; "hard wire this so that we stop going around
in circles".

## The five screens, in order

### 1. Red intro slideshow (home page, every visit, every visitor)
- Full-screen red slides, about 8 seconds, then lands on screen 2 by itself.
- Skip button on every frame.
- Plays every time anyone opens the home page (no once-per-tab, no split test).

### 2. Pick your job (home page): NO SCROLLING
Fits one phone screen, including inside the TikTok and Instagram browsers. Contains only:
- **Top right: "More info"** link (to /how). The student, game and other side links live behind it,
  not on this screen.
- **Slideshow** (flashing, one slide at a time, each with its source on the slide):
  1. The scary layoff news: AI-blamed job cuts, who is cutting and what kinds of jobs (Challenger,
     Microsoft, Intel, Salesforce, Stanford, 10-K headcounts...).
  2. Last: the **JobBreak slide**, the method at a high level: government data (BLS, O*NET), company
     filings (SEC 10-K, 10-Q, 8-K), Census, the statistics and machine learning analyses, validated
     against what actually happened. Links to More info.
- **The question and the box to type your job.**
- **A few job sections** (about 6 big field buttons plus "Other"). Tapping one swaps the buttons for
  that field's jobs in the same space, with Back. Never pushes the page into scrolling.
- Not on this screen: the streaming news ticker (removed), long paragraphs, fun-job chips, mascot,
  at-risk-jobs lists, bottom link rows.
- The screen ends when the visitor picks or types a job.

### 3. Score and offer: NO SCROLLING

**26 Dec 2026 (Bertrand, typed in chat):** "show the selected free careers on the select your career page to show them what they can get if they buy", "but no free scores", "the exotic dancer should be taken out", "lets keep politicians, fisherman, polic officer", "let those be free, with the full reveal of what is given once a user pays", "but users wont be able to see any more free scores beyond those", "generic students not anymore", "they can get basic information". So: the demo jobs are Politician, Fisherman and Police officer; each opens the FULL paid result free; screen 2 gains one line linking them ("Free examples, see what you get"). Every other job's level is gone from the page code, the side panels, the slice chart and the /v1/assess and /v1/whatif answers, for students as well; students keep the basic information (named safer careers, no levels). Students at a school that pays for the portal keep their portal access.

**In force: the score is LOCKED everywhere.** Locked again 13 Dec 2026 (Bertrand: "no more free scores", "just a
few demo scores"), and in the UK too from 25 Dec 2026 ("No free scores anywhere anymore"). Only the four demo
jobs show a level (exotic dancer, politician, mortician, model). UK visitors, who cannot buy yet, see "Your level
and plan are not on sale in the UK yet." and "Email me when they are"; those addresses are stored with the source
`uk_waitlist` and must be written to when UK sales open. The share card prints "?" and the job battle names the
winner without levels, except that demo jobs keep their level on the card. The Plan B and UK notes below are history.

**Plan B, 4 to 13 Dec 2026 (Bertrand: "Yes, start Plan B"; docs/PLAN-B-2026-12-04.md).** The 30
Nov lock had about 500 views and no sales, so the visitor's own score is FREE again and the personal
plan stays paid. Screen 3 now shows:
- **The visitor's level**, with its tier colour, in the page title, description and search snippet too.
- **"Share my level"** in the top bar (event s3_share), so a free result can be passed on.
- Jane's worked example (kept, as the example of the paid plan), the glimpse of the plan with no exposure
  numbers, the price, the coupon box, **"Get the full plan"**, and the refund promise: unchanged.
- **"Not now? Email me my result"**: emails the level and a link back to the job, with the plan offer
  and an unsubscribe link, and keeps the address as an alert on that job.
- Removed while the score is free: the "Free samples" line and the "Free scores are not offered during
  the 99 cent promotion" line.
- The switch is `SCORE_FREE` in server/__init__.py (template global `score_free`). Set it False to go
  back to the locked screen described below, which stays here for reference.

**UK and Canada, from 6 Dec 2026 (Bertrand: "Yes, both", on the drawn screens).** US visitors: no change.
- **Visitors in the UK** see their level free and nothing to buy, until UK VAT is settled. The price,
  coupon, refund and payment lines are replaced by "The full plan is not on sale in the UK yet. Your level
  is free." and the main button is "Email me my result", which opens the email box. That email carries the
  level and no offer. It goes by where the visitor is, not by which country's pay they picked, and
  /checkout refuses the sale as well. The switch is `NO_SALE` in server/geo.py.
- **Visitors in Canada, or on the Canadian pages**, see every price marked US$ (the charge is in US dollars).
- Both get the footer "Pay data: UK (or Canada), change | Sources". "Change" goes to the country line on /how.

The locked version (30 Nov to 4 Dec), kept for reference:
- **The score, locked** (changed by Bertrand, 30 Nov 2026: "I think that giving away free scores is the
  leak"). The screen says the job's AI resilience level (1 to 10, 10 = safe) is ready, but the number
  and its tier colour stay hidden until payment. The level is also kept out of the page title, the
  description and the search snippet while locked. Paid visitors see it as before.
- **Jane's worked example** (Bertrand, 30 Nov: "keep the Jane testimony"): one button opens her video
  and her sample result (her level, the one skill, the safer move). It is the free taste in place of
  the visitor's own score; its button leads to Pay.
- **Three free sample scores** (Bertrand, 30 Nov: "give the free scores for exotic dancer lawyer and
  doctor for free"): a "Free samples" line under Jane links to Dancers (the site's match for "exotic
  dancer"), Lawyers and Family Medicine Physicians, each with its level. On those three job pages the
  score is shown ("Free sample score") and Pay reads "Get the full plan".
- **The promotion line** under the price, shown only while the intro price runs (Bertrand, 30 Nov):
  "Free scores are not offered during the 99 cent promotion."
- **A small glimpse of what is behind the paywall** (a teaser of the personal plan, blurred or
  partial, with no exposure numbers). Nothing else of the research is given away free.
- **The paywall in view:** the price (one-time, no subscription; intro $0.99 until 13 Dec, then
  $4.99), **a place for the coupon code (always shown)**, and the Pay button.
- **The refund promise** under Pay (added by Bertrand, 29 Nov): "Not useful? Full refund within 14 days,
  no questions asked", linking to Help, which states the same policy. Terms must say the same.
- **"Not now? Email me the link"** under the refund promise (Bertrand, 1 Dec 2026: "Email capture first").
  Most visitors are inside TikTok's own browser, where Apple Pay is usually missing. Tapping it opens an email
  box (the coupon box and the Jane and samples box step aside while it is open); the email holds a link back to
  this job's pay screen, to open in Safari or Chrome. The address is kept as an alert on that job, as the screen
  says, with an unsubscribe link in every email.

### 4. Pay options
- Tapping Pay opens the payment options: Apple Pay, Google Pay, Link, card (Stripe embedded
  checkout on jobbreak.ai). In TikTok and Instagram browsers, the prompt to open Safari or Chrome stays.

### 5. After payment: the reward, then more detail in tabs
- First the **reward**: the personal plan, led by the safer "green" move they already qualify for.
- Then **options for more detail** for those who want it, organised as **tabs**, not one long page.
- Scrolling inside a tab is fine, but no tab is exhaustive: short, visual, the detail one tap away.

## Rules that apply to every screen
- Honest: every number on screen has its source on the same slide or card; never invent a source or
  method. Exploratory analyses are labelled as such on /how.
- No-scroll screens (2 and 3) carry a one-line "Sources" link pinned at the bottom instead of the long
  sources footer, so the sources rule and the no-scroll rule both hold.
- One-time payment only. No subscription wording anywhere ("cancel anytime", "renews", "monthly").
- Jobs and careers, never people.
- Tests in tests/test_api.py check this structure (screens 2 and 3 contents, no ticker, coupon field,
  tabs after payment). A change that breaks them is a change to this spec and needs his yes.

## As built (29 Nov 2026, PR after 84)
- Screen 2 field buttons: Office and admin, Food and restaurants, Sales and retail, Transport and
  warehouse, Healthcare, Computers and tech, plus "Other fields". Jobs and other fields page 6 to 8 at a
  time with "More" in the same space. Removed from the home screen: the news ticker, the long
  paragraph, the fun-job chips and mascot, the at-risk jobs list, the bottom links (student, game and
  help links moved to the bottom of /how), the language and theme switches, and the "someone checked"
  popup.
- Slideshow order: Challenger AI cuts, 10-K headcounts, Intel, Microsoft WARN, Salesforce, SEC
  filings trend, Stanford, then the JobBreak method slide.
- Screen 3 is server-rendered in templates/_s3.html (Jane's example in templates/_jane.html). The short "Analyzing your role" animation still
  plays between picking a job and the score. The coupon box is always shown; while the intro price
  runs it explains that the intro price is already the lowest.
- Screen 5: after payment the success page moves on to the plan by itself; the plan is the first tab
  ("Your plan") and the detail tabs sit in one swipeable row above it.

## Approved exception: ads that open a job's score directly (Bertrand, 29 Nov 2026)
- Bertrand approved a TikTok test in which ads name a job and open that job's score screen (screen 3)
  directly, skipping the red intro and the job picker. Visitors who arrive this way still get the
  full screen 3 (locked score, glimpse, Jane, price, coupon, Pay) and "Another job" back to the home screen.
- Organic visits and the current ad still go through screens 1 and 2 as above.
- Plan and ad copy: marketing/tiktok-direct-score-test.md.

## Still free elsewhere (not changed on 30 Nov; for a later decision)
- Closed 25 Dec 2026: the share card image and the job battle no longer print levels.
- The Guess the Level game shows levels for its own fixed set of jobs.
- Visitors who choose the student path see the level before the .edu check.
- The public API (/v1/...) and the page source still carry the number; only someone reading the code
  would see it.
