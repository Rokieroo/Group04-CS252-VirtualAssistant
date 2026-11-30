# Issue #165: onboarding, personal library and weekly summary

Implementation landed in PR #207 and PR #218. Its review state and error handling were tightened, and its test coverage closed, in branch `uiux-dat/165-onboarding-states`. This note maps each done-when to its evidence and holds the protocol for the one check a test cannot make.

## Screens

| Screen | Where | Loading | Empty | Error |
|---|---|---|---|---|
| Onboarding guide (5 steps, can be skipped and reopened) | `components/LearningGuide.tsx`, shown on the course list, upload, review and roadmap | "Loading guide…" | Dismissed state keeps a "Show guide" button | Load failure: alert with the server's reason and "Retry loading guide". Save failure: alert under the guide; the steps stay visible |
| Personal library (UC-15: pinned, hidden, notes per stage, search by course) | `pages/SourcesPage.tsx`, route `#sources` | "Loading sources…" | "No saved sources yet…" vs "No matching sources." | Alert with "Retry" |
| Weekly summary (UC-16) | `components/WeeklySummary.tsx`, loaded by `Workspace.tsx` from `GET /reports/weekly`, route `#schedule` | "Loading weekly summary…" | "No study activity recorded this week yet." and "No stages yet." | Alert with the server's reason and "Retry weekly summary". The report and goal controls remain available when chat fails. |

The gentle reminder (step 4) is `components/WeeklyReminder.tsx`. It can be turned off there or from the summary. Step 5 asked for Vietnamese first. That is superseded by the English-only runtime policy in PR #242. Vietnamese remains accepted as input.

## Done-when evidence

| Done when | Evidence |
|---|---|
| Axe reports no errors; usable by keyboard | Axe scans every #165 screen: `e2e/courses.spec.ts` covers the guide, course list (light and dark) and weekly summary. `e2e/graph.spec.ts` covers the personal library. `e2e/syllabus.spec.ts` "onboarding upload and review steps…" covers upload and review, light and dark. Keyboard: the guide is dismissed with Enter (`courses.spec.ts`); upload → review → confirm runs with keys only (`syllabus.spec.ts` "pasted text… using only keyboard"); stages are reachable from the graph list view (`graph.spec.ts`). |
| Empty, loading and error states on all three screens | `components/LearningGuide.test.tsx`, `pages/SourcesPage.test.tsx`, `components/WeeklySummary.test.tsx` (Vitest). |
| ≥ 4/5 new users finish syllabus → graph → source without help | **Not yet run.** It needs five real people; protocol below. |

Run: `pnpm test` and `PLAYWRIGHT_CHANNEL=chrome pnpm run test:e2e` from `ui/`.

## Usability protocol (done-when 1)

**Participants.** Five people who have never used Pathly. At least two K-12 accounts (birth year under 18, with the parental-consent box) and at least two university accounts. Do not use team members.

**Setup.** Run the production stack (`docs/notes/devops/PRODUCTION.md`), or the backend plus the UI with `VITE_BACKEND_MODE=api` as in `ui/README.md`. Give each participant a fresh browser profile and a real syllabus, such as `eval/syllabus/01_csc10014_problem_framing.pdf`. Start a timer. Then say only: "Make an account, add this syllabus, and open a learning source for one stage of the course."

**Rules.** The facilitator does not point, hint or answer "how do I…?" questions. If the participant asks for help, or is stuck for 2 minutes, record an assist, help once, and keep going.

**Success.** The participant opens a source from a stage's panel within 10 minutes with zero assists.

**Record** one row per participant, then post the table on #165.

| # | Account | Finished | Time (min) | Assists | Where they hesitated |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |

Pass: at least 4 of 5 rows are finished in 10 minutes or less with 0 assists. File each hesitation point as a UI/UX issue whether the run passes or not.
