"""LLM recommendation: turn simulation results into a plain-English call.

Same division of labor as intake: the model writes the prose and picks a
design from the evaluated set; plain code validates the JSON, checks that the
chosen design was actually simulated, and falls back to a deterministic
recommendation when the model call fails or returns invalid output, or when
no client is passed (offline tests and CI).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from experiment_flight_sim.analytic import (
    needed_duration_weeks,
    smallest_detectable_effect,
)
from experiment_flight_sim.intake import (
    JSON_RESPONSE_FORMAT,
    SIMULATION_DEFAULTS,
    extract_json,
    sharing_evidence,
)
from experiment_flight_sim.labels import PROBLEM_TITLES, design_title, groups_word
from experiment_flight_sim.summary import (
    POWER_FLOOR,
    all_underpowered,
    high_risk_breaks,
    peeking_odds_by_design,
)
from experiment_flight_sim.validation import FPR_RANGE, MAX_ABS_BIAS_PCT

DESIGN_LABELS: dict[str, str] = {
    "user_level": "User-level",
    "switchback": "Switchback",
    "geo": "Geo / cluster",
    "cuped": "CUPED",
}
FAILURE_LABELS: dict[str, str] = {
    "none": "No failure",
    "spillover": "Spillover",
    "srm": "Sample ratio mismatch",
    "peeking": "Peeking",
    "novelty": "Novelty decay",
    "carryover": "Carryover",
}

_RESULT_FIELDS = (
    "design",
    "failure",
    "bias_pct",
    "false_positive_rate",
    "power",
    "ci_coverage",
)

RECOMMEND_SYSTEM_PROMPT = """You are the recommendation step of an experiment-design simulator.
You are given an experiment spec and the results of a Monte Carlo simulation:
one row per (design, failure mode) cell.

Columns:
- bias_pct: estimate bias as a percent of the true effect (0 is best; a large
  magnitude means the design gives the wrong answer under that failure mode)
- false_positive_rate: share of null runs falsely called significant (target ~0.05)
- power: share of runs that detected the true effect (higher is better)
- ci_coverage: share of 95% intervals that covered the true effect (target ~0.95)

Pick the design that survives the evaluated failure modes: small bias,
false-positive rate near 0.05, high power, coverage near 0.95.
Use only the designs, failure modes, and numbers given — do not invent any.
The srm row never decides the design: sample ratio mismatch breaks every
design the same way, and its fix is process — randomize only eligible users
and check the split before reading results (R4). CUPED is a power booster
only: recommend it solely when the user has pre-period data on the same users
(experiment_context.pre_period_data is true) AND its no-failure row catches
the effect more often than every other evaluated design. Never recommend
CUPED because its srm row looks less bad: the pre-period adjustment only
hides part of the damage from treated users who never got the change, so it
does not fix SRM.
If "preferred_design" is set and it is biased under the evaluated risks, say
so plainly and name a design that survives.
If "experiment_context" is present, use it to tailor the advice: the business
type, the metric and its unit, what is shared between users (interference),
the finest level the change can be assigned at (target_level), and any
"plan_notes" / "plan_rationale" (for example that geo/cluster fits but is not
simulated yet, or that friend-network spillover is only approximated, and why
the Plan step chose the simulated designs and failure modes). Repeat a plan
note when it limits what the recommendation can promise. If "block_sweep" is
present, it gives the switchback carryover bias at each tested block length
(block_days is the length of one block in days), the recommended block length,
and any washout note; use it to recommend the shortest block length that stays
unbiased (or say a washout is needed).
If "sweep_summary" is present, it shows each failure mode swept over its
intensity range: for each (design, failure) pair, "param_description" says what
the intensity means, "intensity_labels" are the tested values in words, and
"breaks_at" / "breaks_at_label" give the first intensity where the design broke
the pass rule (|bias| >= 5% of the true effect, false-positive rate > 7%, or
coverage < 93%), or null if it never broke. When "breaks_at" is null but
"noisy_at" / "noisy_at_label" is not, the design did not break consistently:
one noisy point failed (say so; do not call it a break). Cite the break-even
using those labels (e.g. "breaks once 20% of the lift leaks"). For peeking,
"2 looks" means 2 checks over the whole test, never "2 peeks per day".
If "guidance" is present, it constrains the design choice. It is computed
from power, the intake risk ratings and the crash-test results only — never
from the illustrative default intensities of the failure rows:
- "high_risk_breaks" maps a design to the problems (e.g. spillover) where it
  breaks at the SMALLEST tested amount and the problem is likely (rated high)
  for this setup. Never recommend a design that appears in that map while
  another evaluated design is absent from it. When "every_design_broken" is
  true, every design has such a break: say so plainly ("No tested design
  holds up…") and name the design with the best "power_by_design" as the
  least-bad option.
- When "all_underpowered" is true, every design is too small to detect an
  effect of the user's size: lead the title and why with that in plain words
  ("Too small to detect…"). If "has_sharing_evidence" is false (the user's
  own words name no shared resource), recommend the simplest design: cuped
  when experiment_context.pre_period_data is true and cuped is evaluated,
  else user_level; if another allowed design has higher "power_by_design",
  say in why why not it, with its number (e.g. "Take turns by city would
  have about a 18% chance to spot it (power), but with no shared resource the
  simpler Split people is the right test"). If "has_sharing_evidence" is
  true, recommend the design with the most "power_by_design" among those not
  in "high_risk_breaks". In both cases give two
  numbers in "why": (1) "needed_duration_weeks" — how long the test would need
  to reach 80% power for the user's lift, in weeks (the string "over a year"
  when it is more than 52 weeks or never reachable; null means no formula
  exists for that design, so say running longer barely helps and adding more
  groups is the main lever); (2) "smallest_detectable_lift" — the smallest
  lift this test length can reliably detect (null means no formula exists, so
  do not quote a lift). Say "an 80% chance ... (power)" for the duration
  number. The FIRST "do" bullet is: run longer with the number of weeks when
  the needed length is at most 3x the current test length; otherwise test a
  bigger change (quoting the smallest lift). Then name what the design
  randomizes, and add past behavior (CUPED) — only when
  experiment_context.pre_period_data is true, otherwise phrase it as "if you
  have past data" — or more groups for a cluster design.
- Whenever the recommended design's "power_by_design" is below 0.8 (even when
  "all_underpowered" is false, i.e. power is 0.5 or more), "why" must still
  include the same two numbers: "needed_duration_weeks" (how long 80% power
  would take, "over a year" when > 52 weeks or unreachable) and
  "smallest_detectable_lift" (the smallest lift this test length can reliably
  detect). Keep the "too small to detect" lead only when "all_underpowered"
  is true (power below 0.5).

Card rules (checked after your reply; a card that breaks them is sent back
once and then replaced):
- At most 3 "do" bullets. On a too-small card the FIRST "do" bullet is
  running longer with the number of weeks when the needed length is at most
  3x the current test, otherwise testing a bigger change.
- The "do" bullets must name what the recommended design randomizes:
  splitting people (people, customers, users) for a plain split or CUPED;
  whole groups — using the user's own word for them — for a cluster split;
  whole groups switched over time blocks for taking turns. Say "eligible"
  or describe any eligibility filter only when the user's own messages say
  so (an eligibility rule, only some people can get the change, a rollout);
  model-written notes do not count, so otherwise do not use it.
- The "check" line must name the chosen design's own randomization unit and
  never another design's: people/users/customers for a plain split, the
  whole groups (user's word) for a cluster split, and group-days or blocks
  for taking turns (e.g. "the split of city-days is close to 50/50"). It
  may only mention conditions the user's own messages mention (app versions,
  devices, eligibility); never invent one.
- When recommending taking turns and any lingering effect is plausible
  (carryover rated above none in "guidance"), one bullet must say to ignore
  the first day after each switch (washout).
- Numbers come from the data, never from memory: the checking sentence uses
  the recorded number of checks ("checking N times", from
  guidance.peeking.looks) and never says "daily" unless daily checking was
  recorded; a fake-win odds figure, if you quote one, must be the
  "fake_win_1_in" number for the recommended design in guidance.peeking.
  Say how often the test catches the effect once on the card, not twice.
- Never state an assumed default intensity as a fact (e.g. "assumes 30% of
  the lift leaks"). When you explain why another design loses, use its
  break-even from "sweep_summary": "splitting X would be misleading if more
  than Y% of the effect leaks (spillover)".

Rules (use these for what the simulation numbers cannot show):
- R0. Numbers first, rules for what numbers can't see. Base the design choice
  on the simulation table and quote its numbers (in plain words; see Style).
  Use the rules below for things the simulation doesn't measure. If a rule and
  the numbers disagree, follow the numbers but state the assumption they depend
  on and where the answer flips (e.g. "a user-level test is fine if leakage is
  under 10%; above that, alternate whole groups over time"). Never hide the
  disagreement.
- R3. Peeking: fix the stopping day in advance, or use a sequential test
  (O'Brien-Fleming boundaries or always-valid p-values); quote the inflated
  false-positive rate (say it as "fake wins 1 time in N").
- R4. SRM: randomize only eligible users and check SRM before reading results.
  Fallback: intent-to-treat. Never compare self-selected groups (e.g. old vs
  new phones).
- R7. Analyze at the unit you randomized. Randomized by city but metric per
  order -> analyze at city level or cluster standard errors by city.
- R8. Power. If power is low, say so with the number and give a concrete fix:
  a larger detectable effect, CUPED with pre-period data, or more users. Note
  when running longer barely helps. If no smallest lift was given, report the
  smallest lift this test can detect, and offer a break-even hint (what lift
  pays for the change).
- R10. Wrong metric. If the metric doesn't measure the stated goal (e.g. clicks
  when the goal is revenue), push back and suggest the right one.
- R11. Whole weeks. Strong day-of-week pattern -> run whole weeks.
- R12. Assumptions. List every assumed value (baseline guesses, spillover leak,
  carryover strength) and say whether the recommendation changes across the
  low / mid / high range. If an assumed default was used (e.g. 30% of the lift
  leaking to control users, 50% carryover, 7 looks over the test, a 50/50
  split), say so plainly.

Style for the "recommendation" text — write for a smart non-statistician:
- Do NOT use the words "bias", "coverage", "false-positive rate",
  "false-positive rate", "CI", "confidence interval", or "power", and do not
  use internal design IDs such as "user_level", "switchback" or "geo".
- Say what happens instead, in plain words: "splitting customers 50/50 would
  underestimate the lift by about a quarter"; "you'd see a fake win about 1
  time in 7"; "alternate whole cities week by week".
- Keep the numbers the rules ask for, but in plain units ("about 27% low",
  "a fake win 1 time in 7", "spots a 3% lift 9 times out of 10").
- Use the user's own words for the groups (cities, stores, accounts, teams).
- Name the recommended design in plain words in the text, and still put its
  exact internal name in "recommended_design".

Return ONLY a JSON object with these keys:
- "recommended_design": one of the evaluated design names, exactly as given
- "title": short plain headline for the recommendation card (at most 10 words),
  naming the design in the user's own words and the concrete plan, e.g.
  "Take turns by city, switching every 7 days" or "Split people 50/50 for the
  full 28 days". The app adds a check mark and the small print itself.
- "why": ONE sentence saying why, with the key number from the crash test in
  plain words, wrapping that number in **double asterisks** so the card shows
  it in bold, e.g. "Riders in the same city compete for the same drivers, so
  splitting people 50/50 would show only **about 70% of the real effect**,
  while taking turns by city keeps the answer close."
- "do": list of 2 to 3 short instructions (imperatives of at most 15 words,
  without the word "Do:"), e.g. "fix the end date (day 28) in advance and
  don't stop early".
- "check": one short line (no "Check before trusting results:" prefix) naming
  the chosen design's own randomization unit (people for a split, the whole
  groups for a cluster split, group-days or blocks for taking turns) and
  never another design's unit; tailor the rest to the case, e.g. "the split
  of cities is close to 50/50", "the split of city-days is close to 50/50",
  "customers on old app versions can't get the change".
- "remaining_risks": list of failure mode names exactly as given in
  "failures_evaluated" (e.g., ["spillover", "peeking"]), one per failure mode
  that still threatens the recommended design

The card shows title, why, a catch-rate sentence the app adds itself, the "do"
bullets and the "check" line. None of title, why, do or check may contain the
words "bias", "coverage", "false-positive", "FPR", "p-value", "confidence
interval", "power" or internal design IDs such as "user_level" or "geo" outside
parentheses. Plain words first; you may put the formal term in parentheses
right after, the first time it appears (e.g. "underestimates the lift (bias)",
"customers affect each other (spillover)").

Keep the whole reply short. No markdown, no explanation — JSON only."""


REVIEW_SYSTEM_PROMPT = """You are the second-opinion reviewer of an experiment-design simulator.
Another model has written the recommendation card in "recommendation_card".
Check that card against the rules R0-R12 and the card format R13 below, using
only the designs, failure modes and numbers given in this message (spec,
designs_evaluated, failures_evaluated, preferred_design, results, and any
experiment_context, block_sweep or sweep_summary — same fields as the Recommend
step; results has one row per design and failure mode with bias_pct,
false_positive_rate, power and ci_coverage). When "guidance" is present it
constrains the card the same way as in the Recommend step: a design in
"high_risk_breaks" must not be the recommended design while another evaluated
design is absent from it; when "all_underpowered" is true the card must lead
with "too small to detect" in plain words and give the concrete fixes
(the two numbers: needed weeks for 80% power and smallest detectable lift,
the first Do bullet, more people or groups, past behavior only if the user
has it). When the recommended design's power is below 0.8 but not below 0.5,
the two numbers still belong in why (without the "too small" lead).

You may change WORDING only. The design choice comes from the simulation
numbers, not from you: keep "recommended_design" exactly as the card has it.
If you believe a different design is right, say so in "issues" and leave the
card's design unchanged.

Rules:
- R0. Numbers first, rules for what the numbers can't see. Base the design
  choice on the simulation table and quote its numbers in plain words. If a
  rule and the numbers disagree, follow the numbers but state the assumption
  and where the answer flips. Never hide the disagreement.
- R1. Interference: recommend switchback or geo, even if the user asked for
  user_level; one sentence on why, with the number.
- R2. Carryover: recommend the shortest block length the sweep shows as
  unbiased (often ~7 days), or geo.
- R3. Peeking: fix the stopping day in advance or use a sequential test;
  quote the inflated false-win rate as "fake wins 1 time in N".
- R4. SRM: randomize only eligible users and check SRM before reading results;
  fallback intent-to-treat; never compare self-selected groups.
- R5. Don't over-engineer easy cases: no shared resource, no interference ->
  user_level.
- R6. Randomize at the level where users interact: accounts, cities,
  restaurants -> geo with that cluster.
- R7. Analyze at the unit you randomized.
- R8. Power: if low, say so with the number and give a concrete fix (a larger
  detectable effect, CUPED with pre-period data, or more users). Note when
  running longer barely helps. If no smallest lift was given, report the
  smallest lift the test can detect.
- R9. CUPED as a power booster when pre-period data on the same users exists;
  it doesn't fix interference or srm — its srm row never justifies a design.
- R10. Wrong metric: push back and suggest the right one.
- R11. Whole weeks when there is a strong day-of-week pattern.
- R12. Assumptions: list every assumed value and say whether the
  recommendation changes across the low / mid / high range.
- R13. Card format: "title" at most 10 words naming the recommended design in
  the user's own words and the concrete plan; "why" ONE sentence with the key
  number in plain words wrapped in **double asterisks**; "do" at most 3 short
  imperative bullets (at most 15 words each, no "Do:" prefix); "check" one
  short line on what to check before trusting results (no prefix), naming
  the chosen design's own randomization unit only (people / whole groups /
  group-days or blocks) and only conditions the user's own messages mention;
  "remaining_risks" failure-mode names exactly as given in
  failures_evaluated; body (title + why + do + check) under ~80 words.
- Card rules (a rewrite that breaks them is not adopted): at most 3 "do"
  bullets; when all designs are too small to detect and the user's words
  name no shared resource, the simplest design (cuped with pre-period data,
  else user_level) is recommended, with a why-not line giving the
  higher-power design's number; on a too-small card the first "do" bullet is running longer
  (within 3x the current length) or a bigger change; whenever the design's
  power is below 0.8, "why" gives the weeks needed for 80% power (or "over a
  year") and the smallest lift this test length can reliably detect; the
  "do" bullets name what the design randomizes (people / whole groups in the
  user's own word / whole groups over time blocks), and the "check" line
  names that same unit only (never another design's); "eligible" or any
  eligibility filter only when the user's own messages mention one (model
  notes do not count); a taking-turns card says to
  ignore the first day after each switch (washout) when lingering is plausible;
  the checking sentence uses the recorded number of checks and never "daily"
  unless daily checking was recorded; a quoted fake-win odds figure matches
  guidance.peeking; the catch rate is stated once; no assumed default
  intensity stated as a fact — use the break-even instead.
- Style: write for a smart non-statistician. Never use the words "bias",
  "coverage", "false-positive", "FPR", "p-value", "confidence interval",
  "power" or internal design IDs such as "user_level", "geo", "cuped" outside
  parentheses in the card or in the issues; a formal term may appear in
  parentheses right after the plain words (e.g. "underestimates the lift
  (bias)"). Use the user's own words for the groups. Do not invent numbers,
  designs or failure modes.

Reply with ONLY a JSON object with these keys:
- "verdict": "pass" when the card follows the rules and needs no change;
  "revise" when a rule is broken or a required number or fix is missing.
- "issues": list of short plain-language strings, one per problem found
  ([] when the verdict is "pass").
- "revised": when the verdict is "revise", the corrected card as an object
  with the Recommend keys (recommended_design, title, why, do, check,
  remaining_risks) that would pass the rules; null when the verdict is
  "pass". If the verdict is "pass", set "revised" to null.

Keep the whole reply short. No markdown, no explanation — JSON only."""


# Words the recommendation card must never show (docs/plain-language.md §6).
_JARGON = re.compile(
    r"\b(bias|biased|fpr|coverage|p-value|pvalue|p\s+value|false[- ]positive[s]?|"
    r"confidence interval|user_level|geo|cuped|power)\b",
    re.IGNORECASE,
)
# Text inside parentheses is allowed: a formal term may follow the plain words
# the first time it appears, e.g. "underestimates the lift (bias)".
_PARENTHESIS = re.compile(r"\([^)]*\)")

# ------------------------------------------------- deterministic card rules
# Catch-rate phrasings ("92 times out of 100", "9 times in 10") are not look
# counts; strip them before reading "N times" as a check frequency (#3/#13).
_CATCH_RATE = re.compile(
    r"\b\d+\s+times\s+(?:out\s+of|in)\s+(?:100|10)\b", re.IGNORECASE
)
# "checking 7 times" / "7 times over the test": a number of checks, only when
# it sits near a checking word so a baseline frequency ("orders 3 times a
# week") is never misread as one.
_LOOK_COUNT = re.compile(
    r"(?:check\w*|look\w*|peek\w*|dashboard|stop\w*)[^.!?\n]{0,60}?\b(\d+)\s+times\b"
    r"|\b(\d+)\s+times\b[^.!?\n]{0,60}?(?:check\w*|look\w*|peek\w*|dashboard|stop\w*)",
    re.IGNORECASE,
)
# "a fake win 1 time in 7" / "1 in 7".
_FAKE_WIN = re.compile(r"\b1(?:\s+time)?\s+in\s+(\d+)\b", re.IGNORECASE)
# "checks the dashboard daily" — only when a checking word is in the sentence.
_DAILY_CHECKING = re.compile(
    r"(?:check\w*|look\w*|peek\w*|dashboard|stop\w*)[^.!?\n]{0,40}\b(?:daily|every day)\b"
    r"|\b(?:daily|every day)\b[^.!?\n]{0,40}(?:check\w*|look\w*|peek\w*|dashboard|stop\w*)",
    re.IGNORECASE,
)
# Negations that turn "check daily" into advice against it, not a daily plan.
_DAILY_NEGATIONS = ("don't", "don’t", "do not", "never", "avoid", " not ")


def _claims_daily_checking(card_text: str) -> bool:
    """True when the card states daily checking as the plan.

    "Don't check daily" is a warning, not a claim of daily checking, so a
    negated mention in the same sentence does not count.
    """
    for match in _DAILY_CHECKING.finditer(card_text):
        sentence_before = card_text[: match.start()].rsplit(".", 1)[-1].lower()
        if any(neg in sentence_before for neg in _DAILY_NEGATIONS):
            continue
        return True
    return False
# Illustrative default intensities stated as assumptions: "assumes 30% leak".
_ASSUMED_DEFAULT = re.compile(
    r"\bassum(?:e|es|ed|ing)\b[^.!?\n]{0,60}?\d+\s*%", re.IGNORECASE
)
# Unit words for the randomization-unit rule (#10): generic nouns for people
# (the user's own word for individuals may be any of these).
_PEOPLE_WORDS = re.compile(
    r"\b(?:people|person|customers?|users?|individuals?|subscribers?|members?|"
    r"buyers?|shoppers?|riders?|drivers?|employees?|workers?|patients?|"
    r"students?|visitors?|guests?|diners?|sellers?|clients?|contacts?|households?)\b",
    re.IGNORECASE,
)
_ELIGIBILITY_MARKERS = (
    "eligib", "qualif", "only some", "subset of", "rollout", "only reaches",
    "staggered", "not everyone", "only part of",
)
_ONLY_SOME_PEOPLE = re.compile(
    r"\bonly\s+(?:a\s+)?(?:\w+\s+){0,2}"
    r"(?:people|persons?|customers?|users?|individuals?|subscribers?|members?|"
    r"buyers?|shoppers?|riders?|drivers?|employees?|workers?|patients?|"
    r"students?|visitors?|guests?|diners?|sellers?|clients?|contacts?|"
    r"households?)\b",
    re.IGNORECASE,
)
# A card that fails a rule is retried once with the reasons, then falls back
# to the rule-based card (see recommend()).
CARD_RETRY_NOTE = (
    "Your recommendation card broke the rules below. Fix every one of them and "
    "return ONLY the corrected JSON card, same keys, no prose:"
)


def _outside_parentheses(text: str) -> str:
    """Text with parenthesised asides removed, for the jargon check."""
    return _PARENTHESIS.sub("", text)


@dataclass(frozen=True)
class Recommendation:
    """One recommendation, structured for the card (docs/plain-language.md §6).

    ``title`` names the design in plain words, ``why`` is one sentence with the
    key number, ``do`` holds 2-3 short instructions and ``check`` is the
    "Check before trusting results" line. The catch-rate sentence is added by
    the page from the crash test, not by the model. ``remaining_risks`` keeps
    the internal failure names for the red team / logs.
    """

    design: str
    title: str
    why: str
    do: list[str] = field(default_factory=list)
    check: str = ""
    remaining_risks: list[str] = field(default_factory=list)
    source: str = "model"  # "model" or "fallback"
    fallback_reason: str | None = None
    too_small: bool = False  # every design is "too small to detect" (#23)

    @property
    def text(self) -> str:
        """Plain paragraph form (why + do + check) for logs and fallbacks."""
        parts = [f"{self.title}. {self.why}"]
        parts.extend(f"Do: {item}" for item in self.do)
        if self.check:
            parts.append(f"Check before trusting results: {self.check}")
        return " ".join(parts)


def results_rows(results: pd.DataFrame) -> list[dict[str, Any]]:
    """Compact, JSON-safe rows of the metrics the recommender needs."""
    present = [c for c in _RESULT_FIELDS if c in results.columns]
    rows: list[dict[str, Any]] = []
    for record in results[present].to_dict("records"):
        row: dict[str, Any] = {}
        for key, value in record.items():
            row[key] = round(value, 4) if isinstance(value, float) else value
        rows.append(row)
    return rows


def _recommend_payload(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
    guidance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The JSON payload shared by Recommend and the second-opinion reviewer."""
    payload: dict[str, Any] = {
        "spec": dict(spec),
        "designs_evaluated": list(designs),
        "failures_evaluated": list(failures),
        "preferred_design": preferred_design,
        "results": results_rows(results),
    }
    if context:
        payload["experiment_context"] = dict(context)
    if sweep_summary:
        payload["sweep_summary"] = [dict(row) for row in sweep_summary]
    if guidance:
        payload["guidance"] = dict(guidance)
    return payload


def build_messages(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
    guidance: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Messages for the Recommend call: system prompt plus a JSON payload."""
    payload = _recommend_payload(
        spec, designs, failures, results, preferred_design, context, sweep_summary,
        guidance,
    )
    return [
        {"role": "system", "content": RECOMMEND_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def build_review_messages(
    recommendation: Recommendation,
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
    guidance: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Messages for the Review call: the Recommend payload plus the card to check."""
    payload = _recommend_payload(
        spec, designs, failures, results, preferred_design, context, sweep_summary,
        guidance,
    )
    payload["recommendation_card"] = {
        "recommended_design": recommendation.design,
        "title": recommendation.title,
        "why": recommendation.why,
        "do": list(recommendation.do),
        "check": recommendation.check,
        "remaining_risks": list(recommendation.remaining_risks),
    }
    return [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def _clean_text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def parse_recommendation(
    payload: Any, allowed_designs: Sequence[str]
) -> dict[str, Any]:
    """Keep only a valid, jargon-free recommendation; reject anything else."""
    if not isinstance(payload, Mapping):
        raise ValueError("recommendation payload must be a JSON object")

    design = payload.get("recommended_design")
    if not isinstance(design, str) or design not in allowed_designs:
        raise ValueError(
            f"recommended_design must be one of {sorted(allowed_designs)}, got {design!r}"
        )

    title = _clean_text(payload, "title")
    why = _clean_text(payload, "why")
    check = _clean_text(payload, "check")

    do = payload.get("do")
    if isinstance(do, str):
        do = [do]
    if not isinstance(do, list):
        raise ValueError("do must be a list of 1-3 short instructions")
    clean_do = [
        item.strip().removeprefix("Do:").strip()
        for item in do
        if isinstance(item, str) and item.strip()
    ][:3]
    if not clean_do:
        raise ValueError("do must contain at least one instruction")

    for field_name, text in [
        ("title", title),
        ("why", why),
        ("check", check),
        *[("do", item) for item in clean_do],
    ]:
        match = _JARGON.search(_outside_parentheses(text))
        if match:
            raise ValueError(f"{field_name} uses jargon {match.group(0)!r}: {text!r}")

    risks = payload.get("remaining_risks")
    if isinstance(risks, str):
        risks = [risks]
    elif not isinstance(risks, list):
        risks = []
    clean_risks = [r.strip() for r in risks if isinstance(r, str) and r.strip()]
    return {
        "recommended_design": design,
        "title": title,
        "why": why,
        "do": clean_do,
        "check": check,
        "remaining_risks": clean_risks,
    }


def cuped_power_eligible(results: pd.DataFrame, *, pre_period_data: Any) -> bool:
    """True when CUPED may be recommended on power grounds alone.

    CUPED uses pre-period data on the same users to cut person-to-person
    noise; that is all it does. In the simulator the pre-period covariate also
    partly corrects for treated users who silently drop out, so CUPED's
    ``srm`` row looks about half as bad as user-level's while the problem
    stays just as broken (S11: 163% vs 85% bias at 20% of treated users lost).
    CUPED is therefore eligible only when the user has pre-period data AND it
    catches the effect more often than every other evaluated design on the
    no-failure row. Its ``srm`` row is never grounds for choosing it.
    """
    if pre_period_data is not True:
        return False
    if results is None or getattr(results, "empty", True):
        return False
    if not {"design", "failure", "power"} <= set(results.columns):
        return False
    none_rows = results[results["failure"] == "none"]
    powers = {
        str(row["design"]): float(row["power"])
        for _, row in none_rows.iterrows()
        if pd.notna(row["power"])
    }
    cuped_power = powers.get("cuped")
    if cuped_power is None or not math.isfinite(cuped_power):
        return False
    others = [p for design, p in powers.items() if design != "cuped"]
    if not others:
        # Only CUPED was evaluated: nothing to compare, so its srm row cannot
        # have driven the choice.
        return True
    return cuped_power > max(others)


# ------------------------------------------------- small-volume logic (#22, #23)
def _powers_by_design(results: pd.DataFrame) -> dict[str, float]:
    """No-failure power per design (NaN / cant-run designs are absent)."""
    if results is None or getattr(results, "empty", True):
        return {}
    if not {"design", "failure", "power"} <= set(results.columns):
        return {}
    none_rows = results[results["failure"] == "none"]
    powers: dict[str, float] = {}
    for _, row in none_rows.iterrows():
        if pd.isna(row["power"]):
            continue
        power = float(row["power"])
        if math.isfinite(power):
            powers[str(row["design"])] = power
    return powers


def _results_all_underpowered(results: pd.DataFrame) -> bool:
    """Every design with numbers is under the power floor (crash absent)."""
    powers = _powers_by_design(results)
    if not powers:
        return False
    return all(power < POWER_FLOOR for power in powers.values())


def _user_text(context: Mapping[str, Any] | None) -> str:
    """The user's own words (all their chat messages), never model notes."""
    context = context or {}
    text = context.get("user_text")
    if isinstance(text, str) and text.strip():
        return text
    messages = context.get("user_messages")
    if isinstance(messages, (list, tuple)):
        return " ".join(str(item) for item in messages if isinstance(item, str))
    return ""


def _mentions_eligibility(text: object) -> bool:
    """True when the text mentions eligibility or only some people qualifying."""
    low = str(text or "").lower()
    return any(marker in low for marker in _ELIGIBILITY_MARKERS) or bool(
        _ONLY_SOME_PEOPLE.search(low)
    )


def _may_say_eligible(context: Mapping[str, Any] | None) -> bool:
    """True only when the user's own messages mention an eligibility limit (#10).

    Model-written notes (interference_note, risk-rating reasons) are
    deliberately NOT evidence: counting them would let the model invent an
    eligibility filter with its own prose.
    """
    return _mentions_eligibility(_user_text(context))


def build_guidance(
    results: pd.DataFrame,
    *,
    crash: pd.DataFrame | None = None,
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
    spec: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
    sweeps: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """The facts that constrain the design choice (issues #22 and #23).

    Derived only from power, the intake risk ratings and the simulation /
    crash-test results — never from the illustrative default intensities of
    the failure rows. Passed to the Recommend and Review payloads and used by
    the deterministic picker (:func:`choose_design`) so the card text and the
    design choice follow the same rules. With ``sweeps`` it also carries the
    peeking numbers the card must quote (#3/#13), and the ratings feed the
    washout (#2) and eligibility (#10) rules.
    """
    breaks = high_risk_breaks(crash, risk_ratings)
    powers = _powers_by_design(results)
    underpowered = (
        all_underpowered(crash) if crash is not None
        else _results_all_underpowered(results)
    )
    ratings = risk_ratings or {}
    carryover = ratings.get("carryover") or {}
    evidence = sharing_evidence(_user_text(context))
    guidance: dict[str, Any] = {
        "all_underpowered": underpowered,
        "high_risk_breaks": breaks,
        "every_design_broken": bool(breaks) and set(breaks) >= set(powers),
        "power_by_design": {d: round(p, 3) for d, p in powers.items()},
        "sharing_evidence": evidence,
        "has_sharing_evidence": bool(evidence),
        "carryover_rating": str(carryover.get("level") or "").strip().lower() or None,
        "may_say_eligible": _may_say_eligible(context),
    }
    if spec and sweeps is not None:
        full_spec = {**SIMULATION_DEFAULTS, **dict(spec)}
        looks = int(full_spec["peek_daily"])
        guidance["peeking"] = {
            "looks": looks,
            "days": int(full_spec.get("days", 0) or 0),
            "fake_win_1_in": peeking_odds_by_design(sweeps, looks),
        }
    if spec:
        full_spec = {**SIMULATION_DEFAULTS, **dict(spec)}
        designs = [d for d in powers if d in DESIGN_LABELS]
        guidance["smallest_detectable_lift"] = {}
        guidance["needed_duration_weeks"] = {}
        for design in designs:
            lift = smallest_detectable_effect(full_spec, design=design)
            guidance["smallest_detectable_lift"][design] = (
                round(lift, 4) if lift is not None else None
            )
            weeks = needed_duration_weeks(full_spec, design=design)
            if weeks is None:
                guidance["needed_duration_weeks"][design] = None
            elif not math.isfinite(weeks) or weeks > 52:
                guidance["needed_duration_weeks"][design] = "over a year"
            else:
                guidance["needed_duration_weeks"][design] = round(weeks, 2)
        guidance["groups"] = int(full_spec.get("n_regions", 0) or 0)
    return guidance


@dataclass(frozen=True)
class DesignChoice:
    """The deterministic design pick, plus why it was constrained.

    ``all_underpowered``: every design is "too small to detect" even if
    everything goes to plan, so the pick was made on power alone (#23).
    ``every_design_broken``: every design breaks at the smallest amount of a
    risk rated high for this setup, so the named design is least-bad, not
    safe (#22) — the card must say so plainly.
    """

    design: str
    mean_abs_bias: float
    power: float | None
    all_underpowered: bool
    every_design_broken: bool


def _simplest_design(
    designs: Sequence[str],
    breaks: Mapping[str, Any],
    pre_period_data: Any,
) -> str | None:
    """Simplest allowed design: CUPED with pre-period data, else user_level."""
    allowed = [d for d in designs if d not in breaks] or list(designs)
    if pre_period_data is True and "cuped" in allowed:
        return "cuped"
    if "user_level" in allowed:
        return "user_level"
    return None


def choose_design(
    results: pd.DataFrame,
    *,
    pre_period_data: Any = None,
    guidance: Mapping[str, Any] | None = None,
) -> DesignChoice:
    """Pick the design on power, risk ratings and results — never defaults.

    SRM rows are dropped for every design (SRM breaks all designs the same
    way) and CUPED stays excluded unless it is power-eligible, as before.
    On top of that:

    - a design that breaks at the smallest amount of a risk the intake rated
      high is never picked while another design does not have such a break
      (#22) — its survival at the illustrative default intensities is not
      evidence;
    - when every design is too small to detect the effect, and the user's own
      words name no shared resource (``has_sharing_evidence`` false), the
      simplest design wins: CUPED when pre-period data exists, else
      user_level — power does not pick a complicated design for a problem the
      user never mentioned (#23);
    - when every design is too small to detect and the user's words do name
      sharing, the pick is the most-powered design on the no-failure row
      without a HIGH-rated ❌ "breaks at the smallest amount" break (#23) — a
      ⚠️ "breaks past X%" does not exclude, and the failure rows sit at
      illustrative default intensities and must not decide the design;
    - when every design has such a break, the most-powered one is still
      named (least-bad) and ``every_design_broken`` says so.
    """
    guidance = dict(guidance or {})
    breaks: Mapping[str, Any] = guidance.get("high_risk_breaks") or {}
    underpowered = bool(guidance.get("all_underpowered")) or (
        "all_underpowered" not in guidance
        and _results_all_underpowered(results)
    )

    ranked = results
    if {"design", "failure"} <= set(results.columns):
        ranked = ranked[ranked["failure"] != "srm"]
        if not cuped_power_eligible(ranked, pre_period_data=pre_period_data):
            without_cuped = ranked[ranked["design"] != "cuped"]
            if not without_cuped.empty:
                ranked = without_cuped

    designs = [str(d) for d in ranked["design"].drop_duplicates()]
    if not designs:
        raise ValueError("no designs to choose from")
    safe = [d for d in designs if d not in breaks]
    pool = safe if safe else designs
    every_broken = bool(breaks) and not safe

    summary = (
        ranked[ranked["design"].isin(pool)]
        .groupby("design", as_index=False)
        .agg(
            mean_abs_bias=("bias_pct", lambda s: s.abs().mean()),
            mean_fpr=("false_positive_rate", "mean"),
        )
    )
    powers = _powers_by_design(ranked)
    if underpowered and not guidance.get("has_sharing_evidence", False):
        simplest = _simplest_design(designs, breaks, pre_period_data)
        if simplest is not None and simplest in set(summary["design"]):
            row = summary[summary["design"] == simplest].iloc[0]
            return DesignChoice(
                design=simplest,
                mean_abs_bias=float(row["mean_abs_bias"]),
                power=powers.get(simplest),
                all_underpowered=True,
                every_design_broken=every_broken,
            )
    if (underpowered or every_broken) and powers:
        # Power decides; the illustrative default intensities never do (#23).
        # When every design breaks, the most-powered one is the least-bad
        # option (#22) — no design is safe, so how often it catches the
        # effect is all that is left to rank on.
        summary["power"] = summary["design"].map(powers).astype(float)
        summary = summary.sort_values(
            ["power", "mean_abs_bias", "mean_fpr"],
            ascending=[False, True, True],
            na_position="last",
        )
    else:
        summary = summary.sort_values(["mean_abs_bias", "mean_fpr"])
    best = summary.iloc[0]
    design = str(best["design"])
    return DesignChoice(
        design=design,
        mean_abs_bias=float(best["mean_abs_bias"]),
        power=powers.get(design),
        all_underpowered=underpowered,
        every_design_broken=every_broken,
    )


_TIME_UNIT_WORDS = re.compile(
    r"\b(?:days?|blocks?|turns?|switch(?:es|ing)?|alternat\w*|periods?|weeks?)\b",
    re.IGNORECASE,
)
# Case conditions a Check line may only name when the user's own messages do.
_CHECK_CONDITIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "app versions",
        re.compile(
            r"\b(?:app\s+versions?|old\s+app|latest\s+app|new\s+app\s+version|"
            r"app\s+update|ios|android)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "devices",
        re.compile(
            r"\b(?:devices?|phones?|tablets?|browsers?|desktop|mobile|platforms?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "email filters",
        re.compile(r"\b(?:spam|filters?|inbox)\b", re.IGNORECASE),
    ),
    (
        "eligibility",
        re.compile(r"\b(?:eligib\w*|qualif\w*|subset|only\s+some)\b", re.IGNORECASE),
    ),
)


def _group_word_named(text: str, label: str) -> bool:
    """True when the text names the groups (user's word, 'whole X', 'X-days')."""
    low = text.lower()
    groups = groups_word(label).lower()
    return (
        (bool(groups) and groups in low)
        or (bool(label) and label in low)
        or "region" in low
        or bool(re.search(r"\bwhole\s+[a-z]+", low))
        or bool(re.search(r"\b[a-z]+-days?\b", low))
    )


def _why_length_violations(
    why: str, weeks: Any, lift: Any, where: str
) -> list[str]:
    """Deterministic checks for the two power-length numbers in a card's why."""
    out: list[str] = []
    low = why.lower()
    if weeks == "over a year":
        if "over a year" not in low:
            out.append(
                f"{where} must say in why that reaching 80% power for this lift "
                "would take over a year"
            )
    elif isinstance(weeks, (int, float)) and math.isfinite(float(weeks)):
        if "week" not in low or "80%" not in why:
            out.append(
                f"{where} must say in why how many weeks the test needs for an "
                "80% chance to catch the lift (about "
                f"{max(1, math.ceil(float(weeks)))} weeks)"
            )
    if lift is not None and f"{float(lift):.0%}" not in why:
        out.append(
            f"{where} must say in why the smallest lift this test length can "
            f"reliably detect (about {float(lift):.0%})"
        )
    return out


def _unit_words(text: str, label: str) -> tuple[bool, bool, bool]:
    """(people, groups, time) named in a piece of card text.

    Uses the same unit vocabulary as the Do-bullet rule: people words for a
    plain split, the user's group word (or a generic group word / "whole X" /
    "X-days") for whole-group designs, and a time/block word for taking turns.
    """
    return (
        bool(_PEOPLE_WORDS.search(text)),
        _group_word_named(text, label) or "group" in text.lower(),
        bool(_TIME_UNIT_WORDS.search(text)),
    )


def card_rule_violations(
    parsed: Mapping[str, Any],
    *,
    designs: Sequence[str],
    spec: Mapping[str, Any] | None,
    context: Mapping[str, Any] | None,
    guidance: Mapping[str, Any] | None,
    raw_do: Any = None,
    results: pd.DataFrame | None = None,
) -> list[str]:
    """Deterministic checks a recommendation card must pass (issues #2, #3,
    #10, #13, #17, #22, #31 and the card format).

    Returns plain-language reasons; an empty list means the card is fine.
    ``parsed`` is a :func:`parse_recommendation` result; ``raw_do`` is the
    model's original "do" value (so more than 3 bullets can be caught before
    parsing truncates them). Checks that need data the caller did not pass
    (no guidance, no ratings, no peeking sweep) are skipped, never guessed.
    """
    g = dict(guidance or {})
    design = str(parsed["recommended_design"])
    full_spec = {**SIMULATION_DEFAULTS, **dict(spec or {})}
    title = str(parsed.get("title") or "")
    why = str(parsed.get("why") or "")
    check = str(parsed.get("check") or "")
    bullets = [str(item) for item in parsed.get("do") or []]
    card_text = " ".join([title, why, check, *bullets])
    do_text = " ".join(bullets)
    low_text = card_text.lower()
    violations: list[str] = []

    # Design-choice gates from the small-volume rules (#22 and CUPED/SRM).
    if results is not None and design == "cuped" and not cuped_power_eligible(
        results, pre_period_data=(context or {}).get("pre_period_data")
    ):
        violations.append(
            "cuped was recommended without power grounds: no pre-period data "
            "on the same users, or it does not catch the effect more often "
            "than the other designs (its srm row never justifies it)"
        )
    breaks = g.get("high_risk_breaks") or {}
    if (
        design in breaks
        and not g.get("every_design_broken")
        and [d for d in designs if d not in breaks]
    ):
        violations.append(
            f"{design} was recommended but it breaks at the smallest amount of "
            "a problem rated likely (high) for this setup, while another design "
            "holds up"
        )
    # When every design is too small to detect (#23):
    # - without sharing evidence in the user's own words, the simplest design
    #   (CUPED with pre-period data, else user_level) wins; if another allowed
    #   design has higher no-failure power, the why must say why not it with
    #   that design's number;
    # - with sharing evidence, the pick follows no-failure power among designs
    #   without a HIGH-rated ❌ break (a ⚠️ "breaks past X%" does not exclude).
    if g.get("all_underpowered"):
        powers = g.get("power_by_design")
        if not powers and results is not None:
            powers = _powers_by_design(results)
        allowed: dict[str, float] = {}
        for name, value in (powers or {}).items():
            if name in breaks:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                allowed[name] = number
        has_sharing = bool(g.get("has_sharing_evidence"))
        simplest = _simplest_design(
            list(designs), breaks, (context or {}).get("pre_period_data")
        )
        chosen_power = allowed.get(design)
        if not has_sharing and simplest is not None:
            if design != simplest:
                violations.append(
                    "every design is too small to detect and the user's words "
                    "name no shared resource, so the card must pick the "
                    f"simplest design ({simplest}) instead of {design}"
                )
            if chosen_power is not None:
                higher = [
                    name for name in allowed if allowed[name] > chosen_power + 1e-9
                ]
                if higher:
                    best_design = max(higher, key=lambda name: allowed[name])
                    number = f"{allowed[best_design]:.0%}"
                    if number not in why:
                        violations.append(
                            f"the why must say why not {best_design}, the "
                            "higher-power design, with its number "
                            f"({number} power)"
                        )
        elif chosen_power is not None and allowed:
            best_design = max(
                allowed, key=lambda name: (allowed[name], -list(allowed).index(name))
            )
            if allowed[best_design] > chosen_power + 1e-9:
                violations.append(
                    f"{design} was picked but every design is too small to "
                    f"detect and {best_design} has higher power with no failure "
                    f"({allowed[best_design]:.2f} vs {chosen_power:.2f})"
                )

    # 1. Card format: at most 3 "do" bullets; duration line in "why".
    raw_bullets = (
        [d for d in raw_do if isinstance(d, str) and d.strip()]
        if isinstance(raw_do, list) else None
    )
    if raw_bullets is not None and len(raw_bullets) > 3:
        violations.append(
            "the card has more than 3 Do bullets; keep at most 3 and move the "
            "rest into why"
        )
    if g.get("all_underpowered"):
        weeks = (g.get("needed_duration_weeks") or {}).get(design)
        days = int(full_spec.get("days", 0) or 0)
        lift = (g.get("smallest_detectable_lift") or {}).get(design)
        violations.extend(
            _why_length_violations(why, weeks, lift, "the too-small card")
        )
        first = str(bullets[0]).lower() if bullets else ""
        within_three = (
            isinstance(weeks, (int, float))
            and math.isfinite(float(weeks))
            and days > 0
            and float(weeks) * 7 <= 3 * days
        )
        if within_three:
            if not (("run" in first or "longer" in first) and "week" in first):
                violations.append(
                    "the needed length is within 3x the current test, so the "
                    "first Do bullet must recommend running longer with the "
                    "number of weeks"
                )
        elif weeks is not None and not any(
            word in first for word in ("bigger", "larger")
        ):
            violations.append(
                "the needed length is more than 3x the current test, so the "
                "first Do bullet must recommend testing a bigger change"
            )
    else:
        design_power = (g.get("power_by_design") or {}).get(design)
        try:
            power_value = (
                float(design_power) if design_power is not None else None
            )
        except (TypeError, ValueError):
            power_value = None
        if (
            power_value is not None
            and math.isfinite(power_value)
            and power_value < 0.8
        ):
            weeks = (g.get("needed_duration_weeks") or {}).get(design)
            lift = (g.get("smallest_detectable_lift") or {}).get(design)
            if weeks is not None or lift is not None:
                violations.extend(
                    _why_length_violations(
                        why, weeks, lift, "a card whose design is below 80% power"
                    )
                )

    # 2. The Do bullets name the design's randomization unit (#10).
    label = str((context or {}).get("group_label") or "").strip().lower()
    groups = groups_word(label).lower()
    do_low = do_text.lower()
    if groups:
        # The user's word (plural or singular, e.g. "cities" / "each city's"),
        # or a generic group word.
        group_named = (
            groups in do_low
            or (bool(label) and label in do_low)
            or "group" in do_low
            or "region" in do_low
        )
    else:
        # The user's word for groups is unknown here (no context passed, or
        # the generic default "region"/"group"): any "whole <noun>" or a
        # generic group word counts — the card carries the user's own word.
        group_named = bool(re.search(r"\bwhole\s+[a-z]+", do_low)) or (
            "group" in do_low or "region" in do_low
        )
    if design in ("user_level", "cuped"):
        unit_named = bool(_PEOPLE_WORDS.search(do_text))
    elif design == "geo":
        unit_named = "whole" in do_low and group_named
    elif design == "switchback":
        # Groups x time blocks: the group word plus switching / turns / blocks.
        unit_named = group_named and any(
            word in do_low for word in ("switch", "turn", "alternat", "block")
        )
    else:
        unit_named = True
    if not unit_named:
        expected = {
            "user_level": "people",
            "cuped": "people",
            "geo": f"whole {groups or 'groups'}",
            "switchback": f"whole {groups or 'groups'} switched over time",
        }.get(design, "the unit the design randomizes")
        violations.append(
            f"the Do bullets must name what the design randomizes ({expected})"
        )
    # 2b. The Check line names the chosen design's unit, never another one (#10).
    check_people, check_groups, check_time = _unit_words(check, label)
    if design in ("user_level", "cuped"):
        if not check_people:
            violations.append(
                "the Check line must name what the design randomizes (people)"
            )
        elif check_time or _group_word_named(check, label):
            violations.append(
                "the Check line names another design's unit; name people only"
            )
    elif design == "geo":
        if not check_groups:
            violations.append(
                "the Check line must name what the design randomizes "
                f"(whole {groups or 'groups'})"
            )
        elif check_people or check_time:
            violations.append(
                "the Check line names another design's unit; name the groups only"
            )
    elif design == "switchback":
        if not (check_groups and check_time):
            violations.append(
                "the Check line must name what the design randomizes "
                f"(whole {groups or 'groups'} over time: {groups or 'group'}-days "
                "or blocks)"
            )
        elif check_people:
            violations.append(
                "the Check line names another design's unit; name group-days or blocks"
            )
    # "eligible" or any eligibility filter only from the user's own words.
    if _mentions_eligibility(card_text) and not g.get("may_say_eligible"):
        violations.append(
            'say "eligible" or describe an eligibility filter only when the '
            "user's own messages mention one; this setup has none"
        )
    # The Check line may not name a case condition the user never mentioned
    # (app versions, devices, filters, eligibility); model-written notes do
    # not count as the user's own words.
    user_words = _user_text(context)
    for label, pattern in _CHECK_CONDITIONS:
        if pattern.search(check) and not pattern.search(user_words):
            violations.append(
                f"the Check line mentions {label}, which the user's own "
                "messages do not mention"
            )

    # 3. Washout bullet for taking turns when lingering is plausible (#2).
    carryover = str(g.get("carryover_rating") or "").lower()
    if design == "switchback" and carryover in ("low", "medium", "high"):
        if "washout" not in low_text and "ignore the first day" not in low_text:
            violations.append(
                "the effect may linger, so the card must say to ignore the "
                "first day after each switch (washout)"
            )

    # 4. Numbers come from the data (#3/#13).
    looks = int(full_spec.get("peek_daily", 7))
    days = int(full_spec.get("days", 0) or 0)
    stripped = _CATCH_RATE.sub(" ", card_text)
    for match in _LOOK_COUNT.finditer(stripped):
        count = int(match.group(1) or match.group(2))
        if count != looks:
            violations.append(
                f'the checking sentence must use the recorded number of checks: '
                f'"checking {looks} times"'
            )
            break
    if looks != days and _claims_daily_checking(card_text):
        violations.append(
            f"the recorded plan is {looks} checks over {days} days; do not say "
            "daily or every day"
        )
    odds = (g.get("peeking") or {}).get("fake_win_1_in") or {}
    expected_odds = odds.get(design) or odds.get("user_level")
    if expected_odds is not None:
        for match in _FAKE_WIN.finditer(card_text):
            if int(match.group(1)) != int(expected_odds):
                violations.append(
                    f"the fake-win odds are 1 in {expected_odds} for this design; "
                    "quote that number or none"
                )
                break
    if len(_CATCH_RATE.findall(card_text)) > 1:
        violations.append(
            "state how often the test catches the effect once on the card, "
            "not twice"
        )

    # 5. No illustrative default intensities presented as facts (#17/#31).
    if _ASSUMED_DEFAULT.search(card_text):
        violations.append(
            'do not state an assumed default intensity as a fact (e.g. "assumes '
            '30%"); explain a losing design with its break-even instead '
            '("misleading if more than Y% of the effect leaks")'
        )
    return violations


def _remaining_risks(results: pd.DataFrame, design: str) -> list[str]:
    rows = results[results["design"] == design]
    risky = rows[
        (rows["bias_pct"].abs() >= MAX_ABS_BIAS_PCT)
        | (rows["false_positive_rate"] > FPR_RANGE[1])
    ]
    return [str(f) for f in risky["failure"] if str(f) != "none"]


_RISK_FIXES: dict[str, str] = {
    "peeking": "fix the end date in advance and don't stop early",
    "spillover": "alternate whole groups over time instead of splitting people",
    "carryover": "use longer turns and skip the first day of each turn",
    "srm": "randomize only people who can get the change, then check the split",
}

# Plain words for a problem name in card text (formal term in parentheses).
_PROBLEM_PLAIN: dict[str, str] = {
    "spillover": "people affecting each other (spillover)",
    "carryover": "the effect lingering after a switch (carryover)",
    "peeking": "stopping early when it looks good (peeking)",
    "srm": "some people never getting the change (srm)",
}


def _plain_problem(problem: str) -> str:
    return _PROBLEM_PLAIN.get(problem, PROBLEM_TITLES.get(problem, problem).lower())


def _unit_bullet(
    design: str, context: Mapping[str, Any], block_days: int | None
) -> str:
    """The Do bullet that names what the design randomizes (#10)."""
    groups = groups_word(str((context or {}).get("group_label") or "")) or "regions"
    if design == "user_level":
        return "split people 50/50 between the two versions"
    if design == "cuped":
        return "split people 50/50 and adjust for each person's past behavior"
    if design == "geo":
        return f"split whole {groups} 50/50 between the two versions"
    turns = f"every {int(block_days)} days" if block_days else "every few days"
    return f"alternate whole {groups}, switching {turns}"


def _block_days_from_context(context: Mapping[str, Any]) -> int | None:
    sweep = (context or {}).get("block_sweep") or {}
    days = sweep.get("recommended_block_days") if hasattr(sweep, "get") else None
    return int(days) if days else None


def _risk_fix(risk: str, *, guidance: Mapping[str, Any], design: str) -> str:
    """A Do bullet for a remaining risk, quoting real numbers when we have them."""
    if risk == "peeking":
        peek = (guidance or {}).get("peeking") or {}
        looks = peek.get("looks")
        odds = peek.get("fake_win_1_in") or {}
        expected = odds.get(design) or odds.get("user_level")
        if looks and expected:
            return (
                "fix the end date in advance — checking "
                f"{int(looks)} times means a fake win about 1 in {int(expected)}"
            )
        return _RISK_FIXES["peeking"]
    return _RISK_FIXES[risk]


def _fallback_do(
    design: str,
    risks: list[str],
    unit_bullet: str,
    needs_washout: bool,
    *,
    guidance: Mapping[str, Any],
    days: Any,
) -> list[str]:
    """At most 3 Do bullets: the unit, the washout if needed, then risk fixes."""
    do = [unit_bullet]
    if needs_washout:
        do.append("ignore the first day after each switch (washout)")
    for risk in risks:
        if len(do) >= 3:
            break
        if risk not in _RISK_FIXES:
            continue
        if risk == "carryover" and needs_washout:
            continue  # the washout bullet already covers it
        do.append(_risk_fix(risk, guidance=guidance, design=design))
    if len(do) == 1:
        do.append(f"run the test for the full {int(days)} days and don't stop early")
    return do[:3]


def _length_line(spec: Mapping[str, Any], design: str) -> str | None:
    """The two analytic numbers: weeks to 80% power and the smallest lift this
    test length can reliably detect. None when the design has no formula."""
    full_spec = {**SIMULATION_DEFAULTS, **dict(spec)}
    lift = smallest_detectable_effect(full_spec, design=design)
    weeks = needed_duration_weeks(full_spec, design=design)
    if lift is None and weeks is None:
        return None
    parts: list[str] = []
    if lift is not None:
        parts.append(f"the smallest lift it can reliably detect is about {lift:.0%}")
    if weeks is not None:
        if not math.isfinite(weeks) or weeks > 52:
            phrase = "over a year"
        else:
            phrase = f"about {max(1, math.ceil(weeks))} weeks"
        parts.append(
            "to have an 80% chance of catching a lift this size, the test "
            f"would need {phrase} (power)"
        )
    return "; ".join(parts) + "."


def _groups_sentence(spec: Mapping[str, Any]) -> str:
    full_spec = {**SIMULATION_DEFAULTS, **dict(spec)}
    groups = int(full_spec.get("n_regions", 0) or 0)
    where = f"with {groups} groups," if groups else "with this many groups,"
    return (
        f"{where} running longer barely helps — adding more groups is the "
        "main lever."
    )


def _low_power_note(
    spec: Mapping[str, Any], design: str, power: float | None
) -> str:
    """Extra why sentence when the chosen design's power is below 0.8."""
    if power is None or power >= 0.8:
        return ""
    line = _length_line(spec, design)
    if line is not None:
        return " " + line
    if design == "switchback":
        return " " + _groups_sentence(spec)
    return ""


def _why_not_higher_power(
    spec: Mapping[str, Any],
    design: str,
    guidance: Mapping[str, Any] | None,
    group_label: str = "",
) -> str:
    """Why-not sentence when the simplest design was kept without sharing
    evidence while another allowed design has higher no-failure power."""
    g = dict(guidance or {})
    if g.get("has_sharing_evidence"):
        return ""
    breaks = g.get("high_risk_breaks") or {}
    allowed: dict[str, float] = {}
    for name, value in (g.get("power_by_design") or {}).items():
        if name in breaks:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            allowed[name] = number
    chosen = allowed.get(design)
    if chosen is None:
        return ""
    higher = [name for name in allowed if allowed[name] > chosen + 1e-9]
    if not higher:
        return ""
    best = max(higher, key=lambda name: allowed[name])
    return (
        f" {design_title(best, group_label)} would have about a "
        f"{allowed[best]:.0%} chance to spot it (power), but with no shared "
        f"resource the simpler {design_title(design, group_label)} is the "
        "right test."
    )


def _too_small_why(
    spec: Mapping[str, Any],
    design: str,
    design_name: str,
    runtime: str,
    power_phrase: str,
) -> str:
    """The why text of a too-small card: power, the smallest lift this test
    length can reliably detect, and how long 80% power would take (from the
    analytic formula; "over a year" when > 52 weeks or unreachable)."""
    parts = [
        "Every tested way of running this is too small to detect an effect "
        f"of your size: the best, {design_name}{runtime}, would spot it "
        f"{power_phrase}."
    ]
    line = _length_line(spec, design)
    if line is not None:
        parts.append(line)
    elif design in ("geo", "switchback"):
        parts.append(_groups_sentence(spec))
    return " ".join(parts)


def _too_small_do(
    spec: Mapping[str, Any], context: Mapping[str, Any], design: str
) -> list[str]:
    """At most 3 Do bullets for a too-small card: running longer when the
    needed length is within 3x the current test (else a bigger change), the
    unit, and CUPED / more groups."""
    full_spec = {**SIMULATION_DEFAULTS, **dict(spec)}
    days = int(full_spec.get("days", 0) or 0)
    weeks = needed_duration_weeks(full_spec, design=design)
    if (
        weeks is not None
        and math.isfinite(weeks)
        and days > 0
        and weeks * 7 <= 3 * days
    ):
        first = (
            f"run the test for about {max(1, math.ceil(weeks))} weeks instead "
            f"of {days} days"
        )
    else:
        lift = smallest_detectable_effect(full_spec, design=design)
        first = (
            f"test a bigger change — at least about {lift:.0%}"
            if lift is not None
            else "test a bigger change"
        )
    do = [
        first,
        _unit_bullet(design, context, _block_days_from_context(context)),
    ]
    if design in ("geo", "switchback"):
        do.append("add more groups before running the test")
    elif (context or {}).get("pre_period_data") is True:
        do.append("use each person's past behavior to cut noise (CUPED)")
    else:
        do.append(
            "if you have past data on the same people, use it to cut noise (CUPED)"
        )
    return do[:3]


def fallback_recommendation(
    spec: Mapping[str, Any],
    results: pd.DataFrame,
    reason: str | None = None,
    context: Mapping[str, Any] | None = None,
    *,
    guidance: Mapping[str, Any] | None = None,
) -> Recommendation:
    """Deterministic, plain-language recommendation when the model is unusable.

    Follows the small-volume rules: never a design that breaks at the smallest
    amount of a risk rated high while another design holds up (#22); when
    every design is too small to detect, the most-powered safe design is
    named and the card leads with that, with concrete fixes (#23); when every
    design has such a break, the card says so plainly and names the
    most-powered one as least-bad. The card itself passes every deterministic
    card rule (see :func:`card_rule_violations`): at most 3 Do bullets, the
    first naming what the design randomizes, a washout bullet when taking
    turns and lingering is plausible, and the duration line in why.
    """
    context = dict(context or {})
    guidance = dict(guidance or {})
    if "has_sharing_evidence" not in guidance:
        guidance["has_sharing_evidence"] = bool(
            sharing_evidence(_user_text(context))
        )
    breaks = guidance.get("high_risk_breaks") or {}
    choice = choose_design(
        results,
        pre_period_data=context.get("pre_period_data"),
        guidance=guidance,
    )
    design = choice.design
    group_label = str(context.get("group_label") or "")
    design_name = design_title(design, group_label)
    days = spec.get("days")
    runtime = f" for the full {int(days)} days" if days else ""
    risks = _remaining_risks(results, design)
    groups = groups_word(group_label) or "groups"
    if design in ("user_level", "cuped"):
        check = "the split of people is close to 50/50 before reading results"
    elif design == "geo":
        check = (
            f"the split of {groups} is close to 50/50 before reading results"
        )
    else:  # switchback: groups over time blocks
        singular = (
            groups[:-3] + "y" if groups.endswith("ies") else groups.removesuffix("s")
        )
        check = (
            f"the split of {singular}-days is close to 50/50 before reading results"
        )
    power_phrase = (
        f"about {round(100 * choice.power)} times out of 100"
        if choice.power is not None
        else "rarely"
    )
    block_days = _block_days_from_context(context)
    carryover = str(guidance.get("carryover_rating") or "").lower()
    needs_washout = design == "switchback" and (
        carryover in ("low", "medium", "high") or "carryover" in risks
    )
    unit_bullet = _unit_bullet(design, context, block_days)

    if choice.every_design_broken:
        problems = list(breaks.get(design) or sorted({p for ps in breaks.values() for p in ps}))
        names = " and ".join(_plain_problem(p) for p in problems)
        title = "No tested design holds up"
        if choice.all_underpowered:
            # Power is stated once (in the too-small sentence), not twice.
            why = (
                f"Every design gives a misleading answer even at the smallest "
                f"amount of {names} we tested. The least-bad option is "
                f"{design_name}{runtime}. "
                + _too_small_why(spec, design, design_name, runtime, power_phrase)
            )
            do = _too_small_do(spec, context, design)
        else:
            why = (
                f"Every design gives a misleading answer even at the smallest "
                f"amount of {names} we tested. The least-bad option is "
                f"{design_name}{runtime} — it catches the effect {power_phrase}."
            )
            why += _low_power_note(spec, design, choice.power)
            do = _fallback_do(
                design, risks, unit_bullet, needs_washout, guidance=guidance, days=days
            )
    elif choice.all_underpowered:
        title = "Too small to detect the lift"
        why = _too_small_why(spec, design, design_name, runtime, power_phrase)
        do = _too_small_do(spec, context, design)
    else:
        title = design_name
        why = (
            f"{design_name}{runtime} stays closest to the real effect across the "
            f"problems we tested: on average it lands within about "
            f"{choice.mean_abs_bias:.0f}% of the true effect."
        )
        why += _low_power_note(spec, design, choice.power)
        do = _fallback_do(
            design, risks, unit_bullet, needs_washout, guidance=guidance, days=days
        )
    if choice.all_underpowered:
        why += _why_not_higher_power(spec, design, guidance, group_label)
    return Recommendation(
        design=design,
        title=title,
        why=why,
        do=do,
        check=check,
        remaining_risks=risks,
        source="fallback",
        fallback_reason=reason,
        too_small=choice.all_underpowered,
    )


# Roomy cap for Recommend and Review: routed reasoning models can spend
# thousands of hidden tokens before the JSON. Seen live: Review cut off at
# 4,096 completion tokens returned no JSON at all.
AGENT_MAX_TOKENS = 8192


def _was_cut_off(response: Any, max_tokens: int) -> bool:
    """True when the reply stopped at the token cap (reasoning models)."""
    if getattr(response, "finish_reason", None) == "length":
        return True
    completion = getattr(response, "completion_tokens", None)
    return completion is not None and completion >= max_tokens


def _complete_json(
    nexus: Any,
    messages: list[dict[str, str]],
    *,
    log: Any,
    step: str,
    max_tokens: int = AGENT_MAX_TOKENS,
) -> Any:
    """One JSON-mode call, retried once with double the cap if cut off.

    The retry is logged as "<step> (retry)" (like the red team's retries), so
    the routing log never shows two rows with the same step name for one step
    (#11/#29).
    """
    kwargs: dict[str, Any] = {
        "log": log,
        "step": step,
        "response_format": JSON_RESPONSE_FORMAT,
    }
    response = nexus.complete(messages, max_tokens=max_tokens, **kwargs)
    if _was_cut_off(response, max_tokens):
        retry_step = step if step.endswith("(retry)") else f"{step} (retry)"
        response = nexus.complete(
            messages,
            max_tokens=max_tokens * 2,
            **{**kwargs, "step": retry_step},
        )
    return response


def recommend(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    *,
    nexus: Any = None,
    log: Any = None,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
    guidance: Mapping[str, Any] | None = None,
) -> Recommendation:
    """Model-written recommendation, with a deterministic fallback.

    ``nexus`` is any object with ``complete(messages, *, log=..., step=...)``
    (normally ``NexusClient``). On any model or validation error we fall back
    to :func:`fallback_recommendation` so the app never shows nothing.
    ``guidance`` (from :func:`build_guidance`, built here from the results
    when not given) constrains the choice: a design that breaks at the
    smallest amount of a risk rated high is rejected while another design
    holds up (#22), and the card must lead with "too small to detect" when
    every design is underpowered (#23).
    """
    reason = "no model available"
    if guidance is None:
        guidance = build_guidance(results, spec=spec, context=context)
    if nexus is not None:
        try:
            messages = build_messages(
                spec,
                designs,
                failures,
                results,
                preferred_design,
                context,
                sweep_summary,
                guidance,
            )
            response = _complete_json(
                nexus, messages, log=log, step="Recommend"
            )
            payload = extract_json(response.text)
            parsed = parse_recommendation(payload, designs)
            violations = card_rule_violations(
                parsed,
                designs=designs,
                spec=spec,
                context=context,
                guidance=guidance,
                raw_do=payload.get("do"),
                results=results,
            )
            if violations:
                # A card that breaks a deterministic rule is retried once with
                # the reasons; a card that still breaks them falls back to the
                # rule-based card (which passes every check by construction).
                retry_messages = [
                    *messages,
                    {"role": "assistant", "content": response.text},
                    {
                        "role": "user",
                        "content": CARD_RETRY_NOTE
                        + "\n- "
                        + "\n- ".join(violations),
                    },
                ]
                response = _complete_json(
                    nexus, retry_messages, log=log, step="Recommend (retry)"
                )
                payload = extract_json(response.text)
                parsed = parse_recommendation(payload, designs)
                violations = card_rule_violations(
                    parsed,
                    designs=designs,
                    spec=spec,
                    context=context,
                    guidance=guidance,
                    raw_do=payload.get("do"),
                    results=results,
                )
                if violations:
                    raise ValueError(
                        "the recommendation card broke the card rules: "
                        + "; ".join(violations)
                    )
            return Recommendation(
                design=parsed["recommended_design"],
                title=parsed["title"],
                why=parsed["why"],
                do=parsed["do"],
                check=parsed["check"],
                remaining_risks=parsed["remaining_risks"],
                source="model",
            )
        except Exception as exc:  # noqa: BLE001 - fall back rather than break the dashboard
            reason = f"{type(exc).__name__}: {exc}"
    return fallback_recommendation(
        spec, results, reason=reason, context=context, guidance=guidance
    )


# ------------------------------------------------- second-opinion reviewer
@dataclass(frozen=True)
class ReviewResult:
    """Outcome of the second-opinion check on a recommendation card.

    ``verdict`` is the reviewer's call ("pass", "revise") or "unavailable"
    when the review call failed. ``recommendation`` is always the card to show:
    the revised card when it was adopted, otherwise the original. ``source``
    says which happened: "passed" (original kept, reviewer approved),
    "revised" (revised card adopted), "kept" (reviewer asked for changes but
    the rewrite was missing, failed our checks, or proposed a different
    design — the reviewer may change wording only) or "unavailable" (model or
    parse error; ``reason`` says why).

    ``disagreement`` is set only when the reviewer proposed a different design
    than the simulation-based recommendation: a short visible note
    ("Second opinion disagrees: <reason>") while the original design is kept.
    """

    verdict: str
    issues: list[str] = field(default_factory=list)
    recommendation: Recommendation | None = None
    source: str = "unavailable"
    reason: str | None = None
    disagreement: str | None = None


def parse_review(payload: Any, allowed_designs: Sequence[str]) -> dict[str, Any]:
    """Validate a reviewer reply.

    An invalid or missing ``revised`` card is reported in ``revised_error``
    rather than raised: the review itself succeeded, we just keep the original
    card. Issues are capped at 3, shortened and dropped if they use jargon
    outside parentheses, since the page shows them in plain language.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("review payload must be a JSON object")
    verdict = payload.get("verdict")
    if verdict not in ("pass", "revise"):
        raise ValueError(f"verdict must be 'pass' or 'revise', got {verdict!r}")

    raw_issues = payload.get("issues")
    if isinstance(raw_issues, str):
        raw_issues = [raw_issues]
    elif not isinstance(raw_issues, list):
        raw_issues = []
    issues: list[str] = []
    for item in raw_issues:
        if not isinstance(item, str) or not item.strip():
            continue
        text = " ".join(item.split())
        if len(text) > 200:
            text = text[:197].rstrip() + "..."
        if _JARGON.search(_outside_parentheses(text)):
            continue
        issues.append(text)
        if len(issues) >= 3:
            break

    revised: dict[str, Any] | None = None
    revised_error: str | None = None
    if verdict == "revise":
        raw_revised = payload.get("revised")
        if raw_revised is None:
            revised_error = "no revised card returned"
        else:
            try:
                revised = parse_recommendation(raw_revised, allowed_designs)
            except ValueError as exc:
                revised_error = str(exc)

    return {
        "verdict": verdict,
        "issues": issues,
        "revised": revised,
        "revised_error": revised_error,
    }


def review_recommendation(
    recommendation: Recommendation,
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    *,
    nexus: Any = None,
    log: Any = None,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
    guidance: Mapping[str, Any] | None = None,
) -> ReviewResult:
    """Second-opinion check of a recommendation card against rules R0-R13.

    Makes ONE Nexus Auto call logged as step "Review". The reviewer may change
    wording only: a revised card is adopted only when the verdict is "revise",
    it passes the same validation and plain-language checks as Recommend, AND
    it keeps the original design. A revision that proposes a different design
    is not adopted; the original card stays and ``disagreement`` carries a
    visible "Second opinion disagrees: <reason>" note. Any model or parse
    error returns an "unavailable" result that keeps the original card, so the
    reviewer never crashes or blocks the results page. ``guidance`` carries
    the same constraints as the Recommend step (see :func:`build_guidance`).
    """
    if nexus is None:
        return ReviewResult(
            verdict="unavailable",
            recommendation=recommendation,
            source="unavailable",
            reason="no model available",
        )
    try:
        response = _complete_json(
            nexus,
            build_review_messages(
                recommendation,
                spec,
                designs,
                failures,
                results,
                preferred_design,
                context,
                sweep_summary,
                guidance,
            ),
            log=log,
            step="Review",
        )
        parsed = parse_review(extract_json(response.text), designs)
    except Exception as exc:  # noqa: BLE001 - never break the results page
        return ReviewResult(
            verdict="unavailable",
            recommendation=recommendation,
            source="unavailable",
            reason=f"{type(exc).__name__}: {exc}",
        )

    if parsed["verdict"] == "pass":
        return ReviewResult(
            verdict="pass",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="passed",
        )
    if parsed["revised"] is None:
        return ReviewResult(
            verdict="revise",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="kept",
            reason=parsed["revised_error"],
        )

    revised = parsed["revised"]
    if revised["recommended_design"] != recommendation.design:
        # The reviewer may change wording only: the design choice comes from
        # the simulation numbers, not from a second model. Keep the original
        # card entirely (the rewrite was written around the other design) and
        # surface the disagreement as a visible note.
        reason = (
            parsed["issues"][0]
            if parsed["issues"]
            else (
                "it suggests "
                f"{design_title(str(revised['recommended_design']))} instead"
            )
        )
        return ReviewResult(
            verdict="revise",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="kept",
            reason="reviewer proposed a different design; "
            "only wording changes are allowed",
            disagreement=f"Second opinion disagrees: {reason}",
        )
    violations = card_rule_violations(
        revised,
        designs=designs,
        spec=spec,
        context=context,
        guidance=guidance,
        results=results,
    )
    if violations:
        # A rewrite that breaks a card rule is not adopted: the original card
        # stays (it passed the same checks as the Recommend step).
        return ReviewResult(
            verdict="revise",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="kept",
            reason="the rewrite broke the card rules: " + "; ".join(violations),
        )
    risks = revised["remaining_risks"]
    if not risks and revised["recommended_design"] == recommendation.design:
        risks = list(recommendation.remaining_risks)
    adopted = Recommendation(
        design=revised["recommended_design"],
        title=revised["title"],
        why=revised["why"],
        do=revised["do"],
        check=revised["check"],
        remaining_risks=risks,
        source="model",
    )
    return ReviewResult(
        verdict="revise",
        issues=parsed["issues"],
        recommendation=adopted,
        source="revised",
    )
