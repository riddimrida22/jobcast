# TikTok test: ads that open a job's score directly (approved by Bertrand, 29 Nov 2026)

Goal: turn each ad click into a score view. Today about 97% of ad visitors leave the home screen
before picking a job, so a score costs about $1.80 in ads. Sent straight to a job's score and pay
screen, a click becomes a score view at about $0.12.

## Campaign
- Ad account JobBreak1128 (aadvid 7713288430700216372), identity @jobbreak.
- New campaign: "JobBreak - Direct score - Conv v1".
- Objective: Sales (website conversions) with the JobBreak pixel. Optimisation event: Submit form
  (the site sends SubmitForm for every score seen, since 29 Nov, PR 87). If TikTok will not offer
  Submit form, use Lead generation (website) with the same event.
- Location United States, ages 18+, all genders, automatic placement on TikTok only.
- Budget: $20 a day at campaign level. Bertrand's rule: same $40 a day in total, so the current
  Traffic campaign goes from $40 to $20 a day at the same time. If TikTok keeps the current
  campaign's $40 locked (guided-mode new-advertiser rebate, 7 days from 28 Nov), do NOT add spend:
  start the new campaign when the lock ends, or ask Bertrand.
- Keep settings that count toward the New Advertiser Coupon (spend matched with credits, up to
  $10,000, earn by 28 Dec 2026, "only certain campaign settings count"): check the coupon badge on
  the campaign before publishing.

## Three ads (one ad group, three ads)
Same videos as the live campaign (marketing/ad-creative/billo/*-tiktok.mp4 and
tiktok-compliant-v1.mp4). CTA: Learn more. Every caption keeps "Info only, not a job offer." (the
earlier "Misleading Opportunity" rejection came from job-offer promises; never say it finds a job).
Levels read from the live site on 29 Nov; check again just before publishing.

| Ad | Caption (under 100 characters) | Landing page |
|---|---|---|
| Office clerks | Office clerks: AI exposure Level 3 of 10 (10 = safe). See why. Info only, not a job offer. | https://jobbreak.ai/jobs/43-9061.00?utm_source=tiktok&utm_campaign=direct_score&utm_content=office_clerk |
| Truck drivers | Truck drivers: AI and robot exposure Level 2 of 10. See why. Info only, not a job offer. | https://jobbreak.ai/jobs/53-3032.00?utm_source=tiktok&utm_campaign=direct_score&utm_content=truck_driver |
| Customer service | Customer service reps: AI exposure Level 4 of 10. See why. Info only, not a job offer. | https://jobbreak.ai/jobs/43-4051.00?utm_source=tiktok&utm_campaign=direct_score&utm_content=customer_service |

## How to judge it (day 3)
On /admin/stats, "By traffic source": TikTok landings, saw a score, saw the score and pay screen,
tapped Pay, payment form loaded, paid. In Ads Manager: cost per Submit form (= cost per score seen).
Win: cost per score seen under about $0.25 and at least some Pay taps. If scores are cheap but
nobody pays, the next step is the pay screen (refund guarantee, Bertrand's call).

## As built (29 Nov 2026, about 23:55 UTC)
- The current campaign could not go below $40 a day (TikTok minimum while it runs), so Bertrand chose to
  add the new campaign at $20 a day on top: $60 a day in total for now.
- This ad account has no TikTok pixel (the site's pixel belongs to the old, locked account), and making one
  needs a phone verification only Bertrand can do. So the test runs as a Traffic campaign optimising
  landing page views: "JobBreak - Direct score - Traffic v1". A Sales (conversion) draft is saved,
  unpublished, for when a pixel exists.
- Ad group "US 18+ - direct to score - 3 jobs": US, 18+, TikTok placement only, $20 a day, running
  continuously. Three ads as in the table above, each with the Danielle, John and Olivia videos, CTA
  "Learn more" only, TikTok's auto-added and auto-generated creatives off, translate/dub and music refresh
  off.
- TikTok auto-filled "selling points" (Limited Time Offer, Best Price Guarantee, 5-Star Reviews, Fast and
  Free Shipping and others). None is true for JobBreak; all were removed before publishing. Check for this
  on every new ad.
