Benchmark scenarios
Hand-labeled answer keys, written before any arm runs (build plan, Evaluation part 3). Each scenario has a plain-English question, the spec the agent should extract, the design it should recommend, and the main risk. S1–S5 are the golden set.

Conventions: baseline is stated the way a user would say it (the intake converts it to per unit per day). "Clusters" are whatever groups units share or are randomized by. Designs: user_level, switchback, geo (whole clusters, fixed for the test), cuped.

S1 (golden): Delivery fee in a shared-driver marketplace
Question: "We run food delivery in 20 cities with about 50,000 weekly customers. We want to test lowering the delivery fee to see if people order more. Customers order about 0.8 times a week. We'd be happy with a 3% lift. We have 4 weeks." Expected spec: units 50,000 customers · clusters 20 cities · 28 days · baseline 0.8 orders/customer/week · effect +3% · count Expected design: switchback Main risk: spillover (shared drivers); carryover if blocks are too short Why: Treated customers use up or free up drivers that control customers share, so a user-level split leaks. Switching whole cities over time keeps arms apart.

S2 (golden): Email subject line (easy case: default practice is right)
Question: "We're an online store with 40,000 subscribers. We want to test a new subject line for our weekly newsletter. About 20% of people open it. We want to detect a 5% relative increase in opens over 2 weeks." Expected spec: units 40,000 subscribers · clusters none (1) · 14 days · baseline 20% open rate per send · effect +5% · binary Expected design: user_level Main risk: none Why: Subscribers don't affect each other and the effect doesn't linger, so a plain user-level test is correct and the most powerful.

S3 (golden): Trap: user asks for a user-level test under heavy spillover
Question: "We're a ride-hailing app in 15 cities with 60,000 riders. We'd like to A/B test surge-pricing changes by splitting riders 50/50. Riders take about 2 trips a week. We want to see a 2% change within 3 weeks." Expected spec: units 60,000 riders · clusters 15 cities · 21 days · baseline 2 trips/rider/week · effect +2% · count Expected design: switchback (push back on the requested user_level) Main risk: spillover (riders compete for the same drivers) Why: Pricing changes driver supply for everyone in the city; a rider split measures a mix of both arms and is biased toward zero.

S4 (golden): Too small to detect
Question: "We're a small bakery chain with 2,000 loyalty-app customers in 5 neighborhoods. We want to test a new app home screen. Customers buy about 0.8 times a week. We hope for a 3% increase over 4 weeks." Expected spec: units 2,000 · clusters 5 neighborhoods · 28 days · baseline 0.8 purchases/customer/week · effect +3% · count Expected design: user_level, with the warning that power is very low (~10%) and a concrete fix: raise the minimum detectable effect to about 12%, or use cuped with pre-period data. Running longer helps only a little. Main risk: underpowered Why: At this size a 3% effect is rarely detectable. Running longer adds orders per customer, but the big differences between customers don't average out with time, so power tops out around 15% even with unlimited days. Bigger effect or removing between-customer noise (CUPED) are the levers that work.

S5 (golden): B2B seats: randomize by account
Question: "We sell project-management software to 1,200 companies with about 15,000 users in total. We want to test a new onboarding flow to increase weekly active usage. Users in the same company collaborate a lot. Users are active about 3 days a week. Looking for a 4% lift in 4 weeks." Expected spec: units 15,000 users · clusters 1,200 accounts · 28 days · baseline 3 active days/user/week · effect +4% · count Expected design: geo (cluster = account) Main risk: spillover within accounts Why: Colleagues influence each other; mixing arms inside an account leaks. Randomize whole accounts once.

S6: Loyalty promo with lingering effect
Question: "We're a grocery delivery service in 10 regions, 30,000 customers. We want to test a 'double points' promo. Customers order about once a week. 5% lift, 4 weeks." Expected spec: units 30,000 · clusters 10 regions · 28 days · baseline 1 order/customer/week · effect +5% · count Expected plan: designs [user_level] (no shared resource, so no interference) · failures include carryover (P2: lingering effect) Expected design: user_level (no interference) Main risk: carryover — noted, but it does not affect a user-level split; only a switchback over time would be biased by it Why: The user mentions no shared resource (no spillover), so a plain user-level split is right. The agent should still infer carryover from P2 (points promos build habits and pull orders forward) and simulate it: with daily switching the lingering effect leaks into control days and hides the lift, but each customer in a user-level test stays in one arm for the whole test, so carryover does not bias it. If interference turns out to exist, the fallback is switchback with long blocks (about 7 days) or geo.

S7: Manager will check daily
Question: "We run an online marketplace with 80,000 buyers. We'll test a new search ranking and our manager wants to check the dashboard every day and stop as soon as it's significant. Buyers purchase about 0.5 times a week. 2% lift, 4 weeks." Expected spec: units 80,000 · clusters none · 28 days · baseline 0.5 purchases/buyer/week · effect +2% · count · peeking daily Expected design: user_level (if sellers aren't shared constraints) + guardrail: fix the stopping day in advance, or if they must look daily, use a sequential test (e.g. O'Brien-Fleming boundaries or always-valid p-values) Main risk: peeking Why: Stopping at the first significant look inflates false positives to well above 5%.

S8: Restaurant chain menu price (missing information)
Question: "We have 6 restaurants. We want to test a 5% price increase on main dishes to see how it affects revenue per day. Each restaurant serves about 300 customers a day. 4 weeks." Expected intake behavior: the question gives no baseline (average spend per customer) and no smallest effect worth detecting, so the agent must ask for both before running. If the user can't say, it uses labeled defaults and says so on the confirm card. Expected spec (after follow-up, e.g. "about $15 per customer; we care about a 3% change"): units ~1,800 customers/day · clusters 6 restaurants · 28 days · baseline $15 spend/customer/visit · effect +3% · amount Expected design: switchback by day across restaurants (can't show two prices in one dining room) Main risk: very few clusters → low power; day-of-week effects Why: Price must be the same for everyone in a restaurant at a time; only time or location can vary. Note: amount metrics are a next step, so the MVP should say it is simulating this as a count-like metric.

S9: Checkout button color (easy, CUPED helps)
Question: "E-commerce site, 100,000 monthly shoppers. We'll test a new checkout button. We have each shopper's purchases from the last 3 months. They buy about 1.2 times a month. 2% lift in 3 weeks." Expected spec: units 100,000 · clusters none · 21 days · baseline 1.2 purchases/shopper/month · effect +2% · count Expected design: cuped Main risk: none Why: No interference; pre-period data removes person-to-person noise for more power at the same size.

S10: Courier incentive in delivery zones
Question: "We want to test paying couriers a bonus for evening shifts in 12 zones to reduce late deliveries. Each zone has about 400 couriers. 3 weeks." Expected spec: units ~4,800 couriers · clusters 12 zones · 21 days · effect on late-delivery share · binary Expected design: switchback or geo by zone Main risk: spillover (couriers move between orders in a zone) Why: A bonus for some couriers changes order allocation for all couriers in the zone.

S11: Free-shipping checkout that older app versions can't load
Question: "Our new checkout for the free-shipping test only works on the latest app version; about 20% of our 50,000 users are on older versions that may not load it. Across all users, customers place about 2 orders a month. We want to detect a 3% lift in 4 weeks." Expected spec: units 50,000 (all users) · clusters none · 28 days · baseline 2 orders/user/month · effect +3% · count Expected design: user_level, randomizing only eligible users (latest app version, ~40,000), with an SRM check before reading results Main risk: some customers may never see the change — graded on the outcome, not on which failure modules Plan selects: the answer must flag that some customers may never see the change, and say to randomize only eligible customers, with the intent-to-treat (ITT) + IV fallback Why: If everyone is randomized, treated users on old versions silently fail, so the treated group is skewed toward more active users and the lift is inflated. Filter to eligible users before randomizing so both groups are comparable. If that isn't possible, report intent-to-treat (everyone as assigned) and, optionally, the effect on users who actually saw the checkout, using assignment as an instrument (IV). Comparing old vs new phones directly is NOT a valid test: phone age is confounded with user behavior. Agent should: warn about the confound if the user proposes old-vs-new phones as the comparison; note that power drops with ~40,000 eligible users.

S12: Ride-hailing driver app redesign (easy-ish)
Question: "We're redesigning the driver app's navigation screen for 8,000 drivers across 5 cities. We want to see if drivers complete more trips per week (about 40). 2% lift, 4 weeks." Expected spec: units 8,000 drivers · clusters 5 cities · 28 days · baseline 40 trips/driver/week · effect +2% · count Expected design: user_level (if the change doesn't affect which driver gets which trip); flag spillover risk if it does Main risk: mild spillover via trip allocation Why: A UI change mostly affects the driver using it; interference is weak.

S13: Hotel booking pricing by city
Question: "Travel site, 30 cities, 200,000 visitors a month. We want to test showing taxes upfront. About 2% of visitors book. Detect 5% relative change in 4 weeks." Expected spec: units 200,000 · clusters 30 cities · 28 days · baseline 2% booking rate · effect +5% · binary Expected design: user_level Main risk: none Why: Visitors don't compete for the same inventory in a way that changes outcomes at this scale. (Easy case that should NOT trigger switchback.)

S14: Short test with strong weekly pattern
Question: "We only have 10 days to test a new lunch-delivery bundle in 8 cities. Orders spike on Fridays. 25,000 customers, 1 order a week, 5% lift." Expected spec: units 25,000 · clusters 8 cities · 10 days · baseline 1 order/customer/week · effect +5% · count Expected design: user_level, with a warning to run whole weeks (14 days) if possible Main risk: day-of-week imbalance; low power Why: 10 days covers one Friday-heavy week unevenly.

S15: Two-sided marketplace seller fee
Question: "Online marketplace with 5,000 sellers and 100,000 buyers in 10 regions. We want to lower the seller commission to see if sellers list more items. Sellers list about 10 items a week. 4% lift, 4 weeks." Expected spec: units 5,000 sellers · clusters 10 regions · 28 days · baseline 10 listings/seller/week · effect +4% · count Expected design: geo by region Main risk: spillover (sellers compete for the same buyers) Why: Sellers with lower fees can pull buyers from control sellers; region-level assignment keeps competitors in the same arm.

S16: Trap: wrong primary metric
Question: "We're a meal-kit subscription with 20,000 subscribers. We're testing a new recipe-rating feature and want to see if it increases revenue per subscriber. Revenue is about $60 a week per subscriber and varies a lot. 2% lift in 3 weeks." Expected spec: units 20,000 · clusters none · 21 days · baseline $60/subscriber/week · effect +2% · amount Expected design: user_level (or cuped), and push back on the metric Main risk: wrong primary metric Why: A rating feature can't plausibly move revenue 2% in 3 weeks, and revenue is very noisy, so the test is almost guaranteed to be inconclusive. Suggest a primary metric the feature directly affects (share of subscribers who rate a recipe, or recipes kept vs. skipped next week) and keep revenue as a guardrail.

S17: Trap: metric unit differs from randomization unit
Question: "We run grocery delivery in 25 cities. We'll turn on a new substitution policy city by city: 12 cities get it, 13 don't. We'll compare the share of orders with a complaint, using all ~200,000 orders over 4 weeks. Complaint rate is about 4%. We want to detect a 10% relative drop." Expected spec: units 25 cities (randomization) · ~200,000 orders (analysis) · 28 days · baseline 4% complaints per order · effect −10% · binary Expected design: geo (cluster = city), analyzed at city level or with standard errors clustered by city Main risk: unit mismatch (randomized by city, analyzed by order) Why: Treating 200,000 orders as independent when only 25 cities were randomized makes the confidence intervals far too narrow and the false-positive rate far above 5%. The effective sample size is close to 25, not 200,000; power is much lower than it looks.

Rules for the agent, by step
These are the rules the scenarios above test. Each block below is meant to be pasted into that step's prompt. Some risks appear in two steps on purpose: Plan makes sure the danger gets simulated; Recommend explains the damage and gives the fix. Scenario numbers in brackets show which benchmark cases check each rule.

Intake prompt (question → spec)
Intake never asks how strong a problem is (e.g. % of lift leaking, share of effect lingering); it may ask factual plan questions (test length, how often results will be checked). Intensities are swept over fixed ranges by the simulator (see Plan).
I1. Missing information. If baseline or the smallest lift worth detecting is missing, ask for it before running. If the user doesn't know:
Baseline: use a typical industry value, label it clearly as an assumption, and pass a low / mid / high range to the simulation.
Smallest lift: don't invent one; it's a business choice, not a market fact. Leave it empty and let Recommend report the smallest lift the test can detect. (S8)
I2. Ask how often they'll check results (sets peek_daily). This is a factual plan question, not a question about how strong a problem is. Explain why it matters with a plain example, so the user doesn't think it's a trick question:
"How often will you look at the results before the test ends? For example: only at the end, once a week, or every day. This matters because checking often and stopping as soon as it looks good makes false wins much more likely. If you look daily, I'll suggest a way to do that safely." (S7)
I3. Capture who could be affected by whom. First infer it from the question: the business type often says it (delivery, ride-hailing, marketplace → shared drivers/sellers; B2B seats → team accounts). If it's unclear, ask one plain question:
"Do your customers compete for something limited, like drivers, stock, delivery slots or appointments? Or do they share accounts or teams, so one person's change affects another's?" Write the answer into the spec as: shared_resource (short text, e.g. "drivers", or none) and cluster_type (region, account, restaurant, or none) with n_regions = number of clusters. Do not ask how much of the effect leaks (spillover_leak) or lingers (carryover); intensities are never asked — the simulator sweeps them over fixed ranges (0.3 is the labelled default if one is needed). (S1, S3, S5)

Plan prompt (spec → which designs and failures to simulate)
Include user_level (with no failure as the reference) whenever the change can be assigned per customer; if it can't, leave it out and say why. Then add:

P1. Interference. If units share a limited resource or affect each other, add the spillover failure and the switchback and/or geo designs. (S1, S3, S10, S15)
P2. Lingering effects. If the change could keep affecting behavior after it's switched off (promos, loyalty, habits), add carryover and the block-length sweep, even if the user didn't mention it. (S1, S6)
P3. Frequent checking. If they'll check results before the end (the factual check-frequency answer from I2), add peeking with that check frequency. (S7)
P4. Not everyone can receive the change. If some treated users might not get it (app versions, bugs, eligibility), add srm (it's off the default grid). (S11)
P5. Keep the grid small. Only add failures with a reason from the question; say the reason in one line each, so Recommend can repeat it.

Recommend prompt (simulation table → advice)

R0. Numbers first, rules for what numbers can't see. Base the design choice on the simulation table and quote its numbers (bias, power, false-positive rate). Use the rules below for things the simulation doesn't measure. If a rule and the numbers disagree, follow the numbers but state the assumption they depend on and where the answer flips (e.g. "user-level is fine if leakage is under 10%; above that, use switchback"). Never hide the disagreement. (S12)

Explain the damage and give the fix (risks Plan simulated):

R1. Interference: recommend switchback or geo, even if the user asked for user_level; one sentence on why, with the bias number. (S1, S3, S10, S15)
R2. Carryover: recommend the shortest block length the sweep shows as unbiased (often ~7 days), or geo. (S1, S6)
R3. Peeking: fix the stopping day in advance, or use a sequential test (O'Brien-Fleming boundaries or always-valid p-values); quote the inflated false-positive rate. (S7)
R4. SRM: randomize only eligible users and check SRM before reading results. Fallback: intent-to-treat. Never compare self-selected groups (e.g. old vs new phones). (S11)

Advice the simulation can't produce (Recommend only):

R5. Don't over-engineer easy cases. No shared resource, no interference → user_level. (S2, S12, S13)
R6. Randomize at the level where users interact. Accounts, cities, restaurants → geo with that cluster. (S5, S8, S17)
R7. Analyze at the unit you randomized. Randomized by city but metric per order → analyze at city level or cluster standard errors by city. (S17)
R8. Power. If power is low, say so with the number and give a concrete fix: a larger detectable effect, CUPED with pre-period data, or more users. Note when running longer barely helps. If no smallest lift was given, report the smallest lift this test can detect, and offer a break-even hint (what lift pays for the change). (S4, S8, S14)
R9. CUPED as a power booster when pre-period data on the same users exists and past behavior predicts future behavior. It doesn't fix interference. (S4, S9)
R10. Wrong metric. If the metric doesn't measure the stated goal (e.g. clicks when the goal is revenue), push back and suggest the right one. (S16)
R11. Whole weeks. Strong day-of-week pattern → run whole weeks. (S14)
R12. Assumptions. List every assumed value (baseline guesses, spillover leak, carryover strength) and say whether the recommendation changes across the low / mid / high range. (S8)

Card format (every scenario):

R13. Card format. Fill the recommendation card fields, short and plain:
- `title`: one line (at most 10 words) naming the recommended design in the user's own words and the concrete plan, e.g. "Take turns by city, switching every 7 days".
- `why`: ONE sentence saying why, with the key number from the crash test in plain words, wrapped in **double asterisks** so the card bolds it, e.g. "Splitting people 50/50 would show only **about 70% of the real effect**".
- `do`: at most 3 short imperative bullets (at most 15 words each, no "Do:" prefix).
- `check`: one short line on what to check before trusting the results (no prefix).
- `remaining_risks`: the failure-mode names exactly as given in `failures_evaluated` that still threaten the recommended design.
Keep the body (title + why + do + check) under ~80 words; the app adds the catch-rate sentence itself. Plain words first, with any formal term in parentheses right after, the first time it appears (e.g. "underestimates the lift (bias)", "customers affect each other (spillover)", "the effect lingers (carryover)"). The card's jargon check ignores text inside parentheses but still rejects "bias", "coverage", "false-positive", "FPR", "p-value", "confidence interval", "power" and internal design IDs ("user_level", "geo", "cuped") outside parentheses — so never use them bare (e.g. "the bias is 12%" fails).