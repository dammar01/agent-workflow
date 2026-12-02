# Documentation

`agent-workflow` is research and staging for [Exoma](https://github.com/dammar01/Exoma). Its
documentation answers why and how well; what the runtime does is Exoma's documentation.

Start with the page that matches your task:

- **Install or use Exoma:** [official runtime documentation](https://github.com/dammar01/Exoma/tree/main/docs).
- **Assess the evidence:** [evaluation](evaluation/README.md), including measurement limits and recent Exoma `1.3.0` runs ([EXP-023](evaluation/exp023-knowledge-2026-11-30/README.md), [follow-up suite](evaluation/followup-2026-12-01/README.md), [verify-continuity](evaluation/verify-continuity-2026-11-26/README.md)).
- **Check research status:** [record inventory](research/README.md#record-inventory), [research questions](research/questions.md), and [research logs](research/logs/2026-12-02.md).
- **Historical design snapshot:** [Playwright E2E revision plan](plans/verify-e2e-playwright-revised.md) (frozen 2026-09-14 trail).
- **Stage a runtime revision:** [staging guide](../RELEASE.md).

| Layer | Answers | Audience | Where |
| --- | --- | --- | --- |
| **Research** | Why was it built this way? What evidence and hypotheses stand behind it? | Maintainers, researchers, reviewers of design decisions | [research/](research/README.md) |
| **Evaluation** | What did it cost and deliver, in a controlled benchmark and in real use? | The same readers, and anyone weighing the results | [evaluation/](evaluation/README.md) |
| **Runtime** | Exactly what does Exoma do, and how is it installed and used? | Anyone using or changing the runtime | [Exoma docs](https://github.com/dammar01/Exoma/tree/main/docs) |

Staging a candidate Exoma commit here: [RELEASE.md](../RELEASE.md). The runtime's release
history through agent-workflow 3.9.0: [CHANGELOG.md](../CHANGELOG.md).

The current pin in [pyproject.toml](../pyproject.toml) is Exoma `1.3.0` at `57933e9`.
Controlled knowledge, continuity, experience-transfer, and decomposition-scaling studies
([EXP-023](evaluation/exp023-knowledge-2026-11-30/README.md), [follow-up suite](evaluation/followup-2026-12-01/README.md))
evaluate this pin; live full delegated staging (`tools/e2e/e2e.py --full`) has not yet run on `57933e9` ([RELEASE.md](../RELEASE.md)).

Previous staging and evaluation snapshots remain bounded to their exact pins:

- `1c9d086` (`1.2.3`): 2026-11-25 staging snapshot (archive removed from working tree; preserved in git history), [real-use cohort CASE-036](evaluation/real-use-benchmark.md), [verify continuity](evaluation/verify-continuity-2026-11-26/README.md), and [headless ticket replays](evaluation/headless-ticket-replays-2026-11-26/README.md).
- `b39cc7a` (`1.0.2`): Windows Codex CLI retry passed all 11 checks after an initial timeout; presence on `main` unverified in that receipt ([13 November staging receipt](evaluation/exoma-staging-2026-11-13/README.md)).
- `38fb1df` (`1.0.2`): installed-host READY results and live Codex preflight/review observations, with full formal approval/execution lifecycle unverified ([12 November staging receipt](evaluation/exoma-staging-2026-11-12/README.md)).
- `a965cf20`: [Exoma regression handoff](evaluation/exoma-handoff-2026-11-10/README.md) separating portable 16-test results and native suite outcomes from provider E2E and deployed hooks.

Internal campaign administration, review packets and deferred experiments remain local
research drafts. The public record retains sanitized findings, methods and their limits.

## Rules between layers

- **Exoma's reference is authoritative for behavior.** When a document here disagrees with
  it about what the runtime does, the reference describes the code; fix the document here.
- **Link, do not copy.** Command flags, config keys, provider security details, and storage
  layouts stay in Exoma's reference.
- **Research records carry provenance and status.** They may say "proposed" or "unknown".
  Records are YAML checked against [research/schema.yaml](research/schema.yaml)
  ([research/CONTRACT.md](research/CONTRACT.md) §16).
- **Research drafts are local only.** Proposed or untested research lives in the git-ignored
  `docs/research-drafts/`; tracked documents never link there. See
  [research/CONTRACT.md](research/CONTRACT.md) §15.
- **Nothing here is runtime input.** The runtime reads `.workflow/` and
  `docs/project-knowledge/` (written only by `promote-write`), never these documents.
