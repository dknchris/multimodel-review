# multimodel-review

A Claude Code skill that reviews the current branch with several models. GPT reviewers and fresh Claude reviewers read the same commit, and your Claude Code session is the only fixer. A run goes through Code, Cleanup, Docs and Final phases, with round caps, and ends with a report.

![The options picker as it opens: Terra at max effort and Astra at xhigh, both at standard speed, run with Freehand, with a Standard review length of Code 20, Docs 2, Final 2 and Spare 2.](assets/picker.png)

`/multimodel-review pick` opens this picker, shown here with the defaults. The "Run GPT reviewers with" row appears where Freehand is installed and signed in.

![The reviewer summary a review ends with: One row per reviewer with its logo, a bar of the findings it raised, and how many were accepted, found alone and rejected, with the winner on top.](assets/summary.png)

Every review ends with this summary of what each reviewer found, shown here for a sample run.

## Install

```bash
git clone https://github.com/dknchris/multimodel-review ~/.claude/skills/multimodel-review
cp ~/.claude/skills/multimodel-review/agents/multimodel-reviewer.md ~/.claude/agents/
```

It needs Python 3, git, and the Codex CLI or the Freehand CLI for the GPT reviewers.

## Use

- `/multimodel-review` starts the default panel: `terra:max astra:xhigh code:20 spare:2`. Fast mode is off unless you add `:fast`, because it draws more usage.
- `/multimodel-review astra:high fable sol:fast code:35` starts your own panel. Each reviewer is `name[:effort][:fast]`, and effort is low, medium, high, xhigh or max.
- Reviewers: GPT terra, astra, sol and luna, and Claude opus (Opus 5.5), fable (Fable 5.2), sonnet (Sonnet 5.5) and haiku (Haiku 5.5). Fast mode is for the GPT models only.
- `runner:freehand` or `runner:codex` picks the CLI that runs the GPT reviewers. With neither, Freehand runs when it is installed and signed in with ChatGPT, and Codex otherwise. Codex reviewers run in a read-only sandbox. Freehand has no read-only mode: Its reviewers have full access to your machine, and only the prompt tells them not to edit. The review stops before triage if a Freehand round left a change in the repository. Freehand runs on a ChatGPT sign-in only, never on an API key.
- Starting a Freehand review counts as trusting the repository. Freehand loads a project's `AGENTS.md` and skills only in a folder marked as trusted in its settings (`projects` in `~/.freehand/config.json`), and it keeps that answer for each git worktree apart. So the review marks the folder it runs in as trusted, and at a later review round removes that mark again once the folder is gone. To keep a repository's instructions away from the reviewers, answer no to Freehand's own trust question for that folder or its main folder: The review never changes an answer you gave.
- `code:<20-50>` caps the Code phase (default 20), and `spare:<2-6>` adds rounds for re-checks after a device test (default 2). Docs and Final get 2 rounds each. Each phase ends at its first clean round.
- `/multimodel-review pick` opens a picker.
- A usage limit doesn't count as a failed reviewer: The session tells you what the runner said, with the reset time when Codex gives one, and asks whether to wait or stop.
- A merge, rebase or reset made during a review stops the next round until you decide, so reviewers never read a range you didn't mean.
- Code sweeps the full diff again after each fix. Sweep 2 always runs after a sweep 1 with fixes; after that, another sweep runs only if the last one found 2 or more bugs on old code (code an earlier sweep reviewed, or older than the branch). There are at most 4 sweeps, and from sweep 2 on only the Codex reviewers sweep. Then delta rounds check the fixes. Each finding is dated with git blame.
- A finding that depends on what a user or caller can do must cite the code that allows it, such as a picker, a setting or a caller. Without that code, the fixer treats the finding as unverified: It rejects it or asks you.
- To give reviewers facts about your project, such as inputs your UI blocks, write them in a doc with `review-constraints` in its file name, such as `docs/review-constraints.md`, and mention its path in the `AGENTS.md` or `CLAUDE.md` at the repo root. Each round's prompt then tells the reviewers to read it, and the fixer reads it before triage.
- Final checks the code written since the last full sweep. A Final finding on code a sweep already reviewed is tagged late: Late P0s are fixed, and late P1s are listed in the report.
- A full-scope round whose diff is over 60 KB is split by folder into slices of at most 40 KB. GPT reviewers review each slice plus a cross-file pass, and each Claude reviewer reviews the whole diff once. All passes run in parallel. A slice pass reports only bugs that its own slice can trigger, and the cross-file pass checks doubts that depend on other slices.

## Test

```bash
python3 tests/test_mmr.py
```

The tests use a fake Codex and a fake Freehand, so they cost no model usage.

## License

MIT. See [LICENSE](LICENSE).
