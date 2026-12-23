# Issue #632: harder "Test me" questions and stricter marking

Updated 2026-12-23, after PR #654. Eval: `python eval/run_formative_difficulty.py --offline`
with `eval/formative_difficulty.jsonl` (155 cases).

Every number here is **offline**. No live model was called and no person rated anything.

## What changed after PR #654

PR #654 was measured on 10 written answers and 5 questions, nearly all about binary search and
hashing, and its rules listed those words. New cases on databases, networks, operating systems,
physics, maths and chemistry, in English and Vietnamese, showed that it let through most wrong
answers outside that topic.

- **Written answers** (`claims.py`, `grading.py`). A statement becomes a list of content words.
  An answer is refused when it changes a number, negates a different word, takes the opposite
  direction, swaps two ideas, or replaces one word in a near copy. It must also hold more than
  60% of the expected ideas. With a live model, the model decides everything except an exact
  match, an empty answer and a comma-separated keyword list. The offline rule is the fallback.
- **Questions** (`verifier.py`). The reasoning check no longer needs binary-search words. The
  explanation has to use the quote and reach the keyed answer. An item is refused when its own
  explanation ends on another choice, reaches the key by a wrong sum ("10 / 2 = 20"), or keys a
  true/false statement against the quote.
- **Level**. A question whose answer stands in the quote and that adds no situation of its own
  counts as recall, whatever level the model claimed.
- **Mix**. A set short of harder questions is asked for once more. If harder ones exist, extra
  recall questions are dropped rather than used as filler (3 to 5 questions). A retake after
  80% also asks again when it has too few analysis questions. A mixed test keeps its hard
  questions when the model returns only multiple choice.
- **Reasons**. A model-written choice question without a usable reason per choice is dropped,
  except in a stage that only has a course outline, which would otherwise have no test.
- **Basic check**. A set with fewer than two questions beyond recall is reported as `basic`, even
  when a model wrote it. Template questions are all labelled recall: PR #654 called 40% of them
  "apply", but they repeat the source.
- **Excerpt**. For a long page the model gets the 1,200 characters with the most lines about the
  topic. Before, one contents line such as "Mục lục: 1 Ngăn xếp" could win over the real section.
- **Blanks**. The hidden word is found by grammar (the noun closing a phrase) instead of lists of
  verbs and adverbs.

## Before and after, same 155 cases

"Before" is `main` at `104d6358`.

| Measure | Before | After |
| --- | --- | --- |
| Wrong written answers that pass: original cases | 0/6 | 0/6 |
| Wrong written answers that pass: new cases | 32/54 | 2/54 |
| Right own-words answers that pass: original cases | 4/4 | 4/4 |
| Right own-words answers that pass: new, English | 14/16 | 16/16 |
| Right own-words answers that pass: new, Vietnamese | 10/12 | 8/12 |
| Good reasoning questions accepted: new cases | 10/14 | 14/14 |
| Bad questions passing the offline check: new cases | 13/17 | 6/17 |
| Filler word, verb or adverb hidden | 11/20 | 0/20 |
| Levels of template questions (recall / apply / analyse) | 60 / 40 / 0% | 100 / 0 / 0% |
| Source-blind pass at 80%, simple cue solver, 3 sets | 0% | 0% |

The new cases come in three groups. The rules were shaped on `dev`. `heldout` and `fresh` were
written by the same author, but run before the rules were adjusted to them. Their first run is
the fairer estimate:

| First run | Wrong answers that pass | Right answers that pass | Questions judged correctly | Good blanks |
| --- | --- | --- | --- | --- |
| `heldout` | 3/19 | 7/9 | 6/9 | 6/6 |
| `fresh` | 1/15 | 5/9 | 7/8 | 5/6 |

`fresh` was run when the rules were otherwise finished. General bugs it showed were then fixed, so
the table above is no longer an independent measurement for any group.

## Known limits

- Offline marking is deliberately cautious. Four of the 12 new Vietnamese own-words answers fail,
  for example "lực càng lớn thì gia tốc càng lớn" for "gia tốc tỉ lệ thuận với lực". They need the
  model. Two wrong answers still pass: one only repeats the topic's words, one turns "only one
  thread" into "every thread". The tests name all six.
- A false claim explained as if it were true, and two right choices, cannot be caught offline
  (6/17 above). In production every model-written question from course material goes through the
  model check, and if that call fails only answers standing in the quote are kept. How well the
  model catches them is **not measured**: the eval's two verdict cases use canned replies.
- Questions for a stage that only has a course outline are not covered by the model check, because
  an outline cannot support an answer.
- With a live model, almost every written answer now costs one request (before: only unclear ones).
- A thin source can still give more than 1 recall question in 5. It is then called a basic check.

## Still open

1. Live run: `python eval/run_formative_difficulty.py --llm --json`, for the share of wrong and
   two-answer questions, real level shares, and how often a model scores 80% without the source.
2. At least 3 teammates take 5 tests each and rate the difficulty.
3. Team decisions: ADR 004 (an answer may be worked out from the quote; page and exact quote stay
   mandatory), the pass mark (unchanged at 80%), and the K-12 mix (gentler first, then standard).
