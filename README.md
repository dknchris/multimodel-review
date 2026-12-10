# multimodel-review

A Claude Code skill that reviews the current branch with several models at once.

- **Many reviewers, one fixer:** GPT reviewers and fresh Claude reviewers read the same commit. Your Claude Code session is the only one that changes code.
- **Four phases:** Code, Cleanup, Docs and Final, with round caps.
- **A report at the end:** What each reviewer found, and what was accepted, rejected or left open.

![The options picker as it opens: Terra at max effort and Astra at xhigh, both at standard speed, run with Freehand, with a Standard review length of Code 20, Docs 2, Final 2 and Spare 2.](assets/picker.png)

*`/multimodel-review pick` opens this picker, shown here with the defaults. The "Run GPT reviewers with" row appears where Freehand is installed and signed in.*

## Install

```bash
git clone https://github.com/dknchris/multimodel-review ~/.claude/skills/multimodel-review
cp ~/.claude/skills/multimodel-review/agents/multimodel-reviewer.md ~/.claude/agents/
```

It needs Python 3, git, and the Codex CLI or the Freehand CLI for the GPT reviewers.

## Use

| Command | What it does |
| --- | --- |
| `/multimodel-review` | Starts the default panel: `terra:max astra:xhigh code:20 spare:2` |
| `/multimodel-review pick` | Opens the picker shown above |
| `/multimodel-review astra:high fable sol:fast code:35` | Starts a panel of your own |

### Reviewers

Write each reviewer as `name[:effort][:fast]`.

| Name | Model | Default effort | Fast mode |
| --- | --- | --- | --- |
| `terra` | GPT Terra | max | With `:fast` |
| `astra` | GPT Astra | xhigh | With `:fast` |
| `sol` | GPT Sol | max | With `:fast` |
| `luna` | GPT Luna | max | With `:fast` |
| `opus` | Claude Opus 5.5 | xhigh | No |
| `fable` | Claude Fable 5.2 | xhigh | No |
| `sonnet` | Claude Sonnet 5.5 | xhigh | No |
| `haiku` | Claude Haiku 5.5 | xhigh | No |

- **Effort:** `low`, `medium`, `high`, `xhigh` or `max`.
- **Fast mode:** Off unless you add `:fast`, because it draws more usage.

### Options

| Option | Values | Default | What it does |
| --- | --- | --- | --- |
| `code:<n>` | 20 to 50 | 20 | Caps the rounds of the Code phase |
| `spare:<n>` | 2 to 6 | 2 | Adds rounds for re-checks after a device test |
| `runner:<name>` | `freehand`, `codex` | Freehand where it is installed and signed in with ChatGPT, Codex otherwise | Picks the CLI that runs the GPT reviewers |

Docs and Final get 2 rounds each. Each phase ends at its first clean round, so the caps are ceilings.

## How a review runs

**Code → Cleanup → Docs → Final → Report**

| Phase | Who | What happens | Looks for |
| --- | --- | --- | --- |
| Code | Reviewers, then the fixer | Sweeps of the full diff, then delta rounds that check each fix | P0, P1 |
| Cleanup | The fixer | Updates stale docs, deletes scaffolding tests, runs the full test suite | |
| Docs | Reviewers, then the fixer | One round on the full diff, then one on the fixes | P2 |
| Final | Reviewers, then the fixer | A check of the code written since the last full sweep | P0, P1 |

| Severity | Meaning |
| --- | --- |
| P0 | Data loss or corruption, a security hole, a crash or a hang |
| P1 | Wrong behavior that a user or caller can hit, or a test that passes without checking what it claims |
| P2 | A doc or comment that says something false about the code |

### Code sweeps

- Sweep 1 reviews the full diff. Sweep 2 always runs after a sweep 1 with fixes.
- Another sweep runs only if the last one found 2 or more bugs on old code: Code an earlier sweep reviewed, or code older than the branch.
- There are at most 4 sweeps. From sweep 2 on, only the GPT reviewers sweep.
- Delta rounds then check the fixes.
- Each finding is dated with git blame.

### Late findings in Final

A Final finding on code a sweep already reviewed is tagged late. Late P0s are fixed, and late P1s are listed in the report.

### Large diffs

- A full-diff round over 60 KB is split by folder into slices of at most 40 KB.
- GPT reviewers review each slice plus a cross-file pass. Each Claude reviewer reviews the whole diff once. All passes run in parallel.
- A slice pass reports only bugs that its own slice can trigger. The cross-file pass checks doubts that depend on other slices.

## Codex or Freehand

| | Codex | Freehand |
| --- | --- | --- |
| Runs the GPT reviewers when | Freehand can't run, or you pass `runner:codex` | It is installed and signed in with ChatGPT, or you pass `runner:freehand` |
| What reviewers can touch | Nothing: They run in a read-only sandbox | Your whole machine: Freehand has no read-only mode, and only the prompt tells them not to edit |

With Freehand:

- The review stops before triage if a round left a change in the repository.
- It runs on a ChatGPT sign-in only, never on an API key.

### Folder trust in Freehand

Starting a Freehand review counts as trusting the repository.

- **Why:** Freehand loads a project's `AGENTS.md` and skills only in a folder marked as trusted in its settings (`projects` in `~/.freehand/config.json`). It keeps that answer for each git worktree apart.
- **What the review does:** It marks the folder it runs in as trusted. At a later review round it removes that mark again once the folder is gone.
- **To opt out:** Answer no to Freehand's own trust question for that folder or its main folder. The review never changes an answer you gave.

## What the review guards against

| Situation | What happens |
| --- | --- |
| A reviewer hits a usage limit | It doesn't count as a failed reviewer. The session tells you what the runner said, with the reset time when Codex gives one, and asks whether to wait or stop. |
| You merge, rebase or reset during a review | The next round stops until you decide, so reviewers never read a range you didn't mean. |
| A finding depends on what a user or caller can do | It must cite the code that allows it, such as a picker, a setting or a caller. Without that code the fixer treats it as unverified: It rejects the finding or asks you. |
| Fixes to one piece of code keep drawing new P0 or P1 findings | After 3 such rounds in a row, the fixer rewrites that piece once and writes down its decisions: What the code handles, and what it leaves out and why. Later rounds hold to that record, and the report shows it. |

## Tell the reviewers about your project

Give reviewers facts they can't see in the diff, such as inputs your UI blocks:

1. Write the facts in a doc with `review-constraints` in its file name, such as `docs/review-constraints.md`.
2. Mention its path in the `AGENTS.md` or `CLAUDE.md` at the repo root.

Each round's prompt then tells the reviewers to read it, and the fixer reads it before triage.

## The report

![The reviewer summary a review ends with: One row per reviewer with its logo, a bar of the findings it raised, and how many were accepted, found alone and rejected, with the winner on top.](assets/summary.png)

*Every review ends with this summary of what each reviewer found, shown here for a sample run.*

## Test

```bash
python3 tests/test_mmr.py
```

The tests use a fake Codex and a fake Freehand, so they cost no model usage.

## License

MIT. See [LICENSE](LICENSE).
