---
name: multimodel-review
description: "Run the multi-model review loop on the current branch: GPT reviewers (Terra and Astra by default; Sol and Luna optional), run through the Freehand CLI or the Codex CLI, and Claude reviewers (Opus, Fable, Sonnet and Haiku, all optional), with this session as the only fixer, through Code, Cleanup, Docs and Final phases. With no options it starts with terra:max astra:xhigh code:20 spare:2. Typed options change the reviewers, each one's effort and GPT fast mode, the CLI that runs the GPT reviewers, and the review length, and `pick` opens a picker for them. Runs only when the user invokes /multimodel-review, because one run can use many max-effort reviewer runs."
disable-model-invocation: true
argument-hint: "[pick | terra:max astra:xhigh code:20 spare:2]"
---

# Multi-model review (GPT + Claude)

Independent reviewers read the same prompt at the same commit. This session is the only fixer. Run it from a session on Opus 5.5 at high effort.

**Options:** $ARGUMENTS

## Settings

- Round caps: Code 20 to 50 (default 20; the picker's Standard, Long and Max are 20, 35 and 50), Docs 2, Final 2, plus 2 to 6 spare rounds for evidence rounds and a last-round docs fix (default 2). Hard stop: Their sum, 26 by default. Each phase ends at its first clean round, so the caps are ceilings. Up to 4 Code rounds are full sweeps, and they count toward the Code cap.
- Reviewers: Terra (gpt-6.1-terra) and Astra (gpt-6.2-astra) by default. Optional: Opus (Opus 5.5), Fable (Fable 5.2), Sol (gpt-6.2-sol), Sonnet (Sonnet 5.5), Haiku (Haiku 5.5) and Luna (gpt-6-luna). The Fable reviewer is Fable 5.2 (`claude-fable-5-2`), not an earlier Fable: Claude reviewers run as Agents by model name, which the app resolves to its newest version.
- Effort is set for each reviewer, per run: low, medium, high, xhigh or max. Defaults: Astra xhigh, the other GPT models max, Claude models xhigh.
- Default panel: `terra:max astra:xhigh code:20 spare:2`.
- Runner: One CLI runs all of a run's GPT reviewers, Freehand or Codex, set with `runner:freehand` or `runner:codex`. With none given, Freehand runs when it is installed and signed in with ChatGPT, and Codex otherwise. Codex reviewers run in a read-only sandbox. Freehand has no read-only mode: Its reviewers have full access to the machine, and only the prompt tells them not to edit. Freehand runs on the owner's ChatGPT sign-in only. If Freehand or its sign-in fails, stop and tell the owner: Never switch to Codex or to an API key on your own.
- Fast mode (priority tier) is set for each GPT reviewer, per run, and is off unless `:fast` is given, because it draws more usage. It never applies to Claude models. Freehand has no switch for it, so the helper sets the tier in each session's own settings, and nothing shows whether the service really ran the pass faster. The tier is the owner's choice for the whole run: Every rerun and retry keeps it, so never add `--standard-tier` on your own, even after a garbled answer on the fast tier.
- Each GPT reviewer run is stopped after 10 minutes of silence or 60 minutes in total. Crashes and empty answers get 1 rerun. A garbled answer, which is noise from a failing model, is retried twice on the same tier. If the third try is garbled too, the round stops until the owner decides. A usage limit doesn't use up that rerun. An answer is never rerun because of its format.

The helper below enforces these limits and keeps all state in `~/.claude/multimodel-review/`, outside every repo, because a long run gets compacted and the report can't be rebuilt from memory. Write its path out in full each time, and add `--repo <path>` before the subcommand if the shell isn't inside the repo:

```bash
python3 ~/.claude/skills/multimodel-review/scripts/mmr.py status
```

Below, `mmr <command>` is short for that full call.

## Start or resume

1. Run `mmr status`. If an unfinished run exists, continue from its `Next:` line, with the reviewers it lists.
2. Choose options, before any other step, so the owner sees them right away:
   - If the Options line above is only `pick` (or `picker`): Show the picker (next two bullets).
   - Otherwise, whether it's empty or not: Run `mmr options "<options>"` and show no picker. Empty means the defaults, `terra:max astra:xhigh code:20 spare:2`. If it fails, show the owner its one-line error and stop. Each reviewer is `name[:effort][:fast]`: Effort defaults to xhigh for Astra and Claude models and max for the other Codex models, and a GPT model runs at standard speed unless `:fast` is given. `code:<20-50>`, `spare:<2-6>` and `runner:<freehand|codex>` are optional (defaults 20 and 2, and the runner as Settings says). The `Settings:` line names the runner it chose. If it also prints a `Runner:` line, Freehand is installed but can't run, so tell the owner in one line.
   - Picker, if `show_widget` is available: Call `read_me` once with modules `["interactive"]`. Then run `mmr picker` and pass everything after its `Widget code:` line, unchanged, as `widget_code`, with title `multimodel_review_options`. End the turn and wait. Its button sends "Start the review with <options>.", in the same typed form, for example "terra:max astra:xhigh code:20 spare:2". Where Freehand can run, the picker also offers the runner and sends it. Run `mmr options "<options>"` on them. If the owner's message says the picker didn't load, run `mmr picker --offline` and show that instead.
   - Picker in a terminal (no `show_widget`): One AskUserQuestion call with four questions: Reviewers (multi-select: Terra and Astra first, as the defaults, then Opus, Fable; Sol, Sonnet, Haiku and Luna through Other), GPT models in fast mode (multi-select: None first as the default, then Terra, Astra, Sol; Luna through Other), effort (the defaults: Astra and Claude xhigh, other GPT max; everything high; everything medium), and review length (Standard `code:20`, Long `code:35`, Max `code:50`). Ignore a fast pick that isn't a chosen reviewer. Write the answers in the typed form and run `mmr options "<options>"` on them. If its `Settings:` line says the GPT reviewers run on Freehand, ask one more question with buttons: Run them with Freehand (full access to this machine) or with Codex (read-only). For Codex, add `runner:codex` and run `mmr options` again.
3. Write a 3-5 line intent to a scratchpad file with the Write tool: what the change should do and for whom. Take it from the request, this conversation, PR text, commits or the uncommitted diff. Reviewers can't judge "wrong behavior" without it. If it's unclear, ask the owner one question with buttons.
4. Read `git status --short`. Everything unignored gets committed into the snapshot, so pick out anything unrelated to this change (a stray folder, notes) and pass it as `--leave-out <path>`. If you can't tell, ask with buttons.
5. Run `mmr init --intent-file <file> --trailer "<attribution line>" --spec "<options>"`, with the options exactly as the `Init:` line of `mmr options` printed them, adding `--base <base>` only if the owner named one and `--leave-out <path>` as needed. The base defaults to the remote's default branch, and the review starts from the merge-base. Invoking this skill is the owner's OK for what init does:
   - On the base branch or a detached HEAD, it creates `multimodel-review/<time>` first, so WIP commits never land on the base.
   - Uncommitted work becomes one WIP snapshot commit, so all reviewers read the same commit. Nothing is pushed.
   - Exit code 5 means some files look like secrets, are over 20 MB, or are embedded repositories. Nothing has changed yet. Ask the owner with buttons: Leave them out (`--leave-out`) or include them (`--allow-flagged`).
   - "Nothing to review" means no commits and no uncommitted work. Ask the owner which commits to review, then pass `--base <commit>`.
6. Tell the owner in one line if init created a branch or a snapshot.

## One round

1. Run `mmr next --phase <code|docs|final|evidence>`. It builds the prompt file and prints its path, the run's settings and one `Claude Agent` line per Claude reviewer, with its model, effort and answer file. Exit code 3 means a cap was hit: Go to Done.
   - Exit code 6 means the branch's history changed since the review started. Ask the owner with buttons. After a merge, which brings other work into the range: Review it as part of this run (`--allow-merges`), or start a new run on the merged branch (`mmr stop`, then init with `--new`). After a rebase, reset or squash, which drops the commit the review started from: If the owner rewrote the branch on purpose and its content is what was reviewed, such as a squash before a device test, pass `--allow-rewrite`. Otherwise stop this run and start a new one.
   - `Last allowed round`: When `next` prints this, triage before you edit anything. In Code and Final, `close` takes no fix in that round, because no round would re-review it, so mark what you would have fixed `open`. In Docs it takes the fix, and the report lists it as unchecked.
   - Test and device results: When a test run or a device showed something the reviewers should know, such as a failure you can't explain, tests that were skipped, or what a device did, add `--note "<what it showed>"` or `--note-file <file>` to any round's `next`. The prompt carries it to every reviewer.
   - Split rounds: A full-scope diff over 60 KB is split by folder into slices of at most 40 KB, plus a cross-file pass that gets every file's hunk headers. A slice pass reports only bugs that its own slice can trigger, and leaves doubts that depend on another slice to the cross-file pass. Then `next` prints a `Split:` line and one prompt per part. GPT reviewers review every slice and the cross-file pass. Each Claude reviewer reviews the whole diff once, in a `whole` part, so `next` prints one `Claude Agent <name> whole` line per Claude reviewer. All passes run in parallel. When the panel is only GPT or only Claude, every reviewer reviews every slice and the cross-file pass. `MMR_CLAUDE_SLICES=1` puts Claude reviewers back on every slice.
   - Sweeps 2 on: From full Code sweep 2 on, only GPT reviewers review, when the panel has one. `next` prints `<name>: No pass this round` for each Claude reviewer instead of a `Claude Agent` line, so start no Agent for it. Delta, Docs and Final rounds have every reviewer.
2. Start every reviewer `mmr status` lists, in one message. Name each task exactly as `next` prints under `Task names`, as the Bash or Agent `description`, such as `Terra: Code round 3`, so the owner's task list reads the same in every review. For a rerun add `, rerun`, and for a single slice `, slice <name>`. A Claude reviewer with one Agent per slice gets `, slice <name>` on each.
   - Each GPT reviewer (terra, astra, sol, luna): Bash with `run_in_background`: `mmr gpt --reviewer <name>`. It runs on the run's runner, and in a split round this one call runs all of that reviewer's slices at once. On Codex, the helper runs it with `-s read-only`, apps, plugins and subagents off, web search on, its own logs, and the time limits. Never use workspace-write or `--dangerously-bypass-approvals-and-sandbox`, the companion script, or the rescue subagent. On Freehand, the helper sends the prompt with a read-only reminder, on the ChatGPT sign-in only, with the same logs and time limits. Never start `freehand` yourself for a review pass. The call's own completion notice tells you the reviewer finished, and its output has one line per pass with the status and finding count. Start no Monitor beside it, even where a standing rule asks for one on long jobs: The runner stops a silent or overlong pass itself and logs a reading a minute.
   - Each Claude reviewer (opus, fable, sonnet, haiku): A fresh Agent with `subagent_type: "multimodel-reviewer"`, `model` and `effort` from its `Claude Agent` line, and the prompt "Review round file: <prompt path>". In a split round, start one Agent per `Claude Agent` line, each with its own part's prompt. That agent has read and web tools, but no shell or edit tools. If the type isn't available, use `Plan` with the same model and effort and tell it to use only Read, Grep and web search.
3. When a Claude Agent returns, Write its final message unchanged to its answer file from step 1, then run `mmr claude-result --reviewer <name> --seconds <duration_ms / 1000>`. In a split round, add `--slice <part>` when the reviewer has more than one pass; a single `whole` pass needs none.
4. Run `mmr barrier`. Edit nothing until it passes. For a pass that isn't `ok`:
   - `crash`, a missing answer, or `malformed`, which is an empty answer: Rerun only that reviewer, at the same commit; the round doesn't count again. In a split round, rerun only its failed slice: `mmr gpt --reviewer <name> --slice <slice>`. For a Claude reviewer, spawn a fresh Agent and repeat step 3. Tell the owner in one line only if the rerun also fails.
   - `limit`: The runner hit its usage limit, and the pass's line shows its message. Codex's message has the reset time. Freehand's has none, only a link to the owner's usage page. It doesn't use up the rerun. Tell the owner the reset time, or that Freehand gave none, and ask with buttons: Wait and rerun after it, or stop the run. Don't rerun before the reset, or before the owner says so when there is no reset time. In a split round, `mmr gpt --reviewer <name>` reruns every slice the limit stopped.
   - `garbled`: The answer is noise with no readable sentences, which means the model is failing. The helper retries a garbled GPT pass twice by itself, on the same speed tier as before, so a GPT pass shows `garbled` only after three such answers in a row. For a Claude reviewer, do the same yourself: A fresh Agent with the same prompt, then `mmr claude-result`, up to twice. If the third answer is garbled too, start nothing more: no rerun, no triage, no next round. Tell the owner which reviewer it was, in one line, and ask with buttons how to go on:
     - Continue without <name>: `mmr drop --reviewer <name> --reason "<why>"`. The round closes on the other reviewers' answers, and <name> leaves the review from then on.
     - Replace <name> with another model: Ask which one with buttons, from the reviewers not on the panel. Then run `mmr replace --reviewer <name> --with <new>[:effort][:fast] --reason "<why>"` and start the new reviewer as its output says. It takes over <name>'s unanswered passes in this round, and its place in the rounds after.
     - Stop the review: `mmr stop --reason "<why>"`, then Done.
     - Try <name> once more: Only if the owner asks for it. `mmr gpt --reviewer <name> --after-garbled`, with `--slice <slice>` in a split round, or for a Claude reviewer a fresh Agent and `mmr claude-result` with `--after-garbled`.
   - Exit code 4 with `didn't start` or `the review prompt wasn't sent`: Freehand or its sign-in failed. Start nothing more for that reviewer. Tell the owner what it said and ask with buttons: Rerun once the owner has signed in with `freehand login`, go on with Codex (`mmr runner codex --reason "<why>"`, then rerun the reviewer), or stop the review.
   - Barrier exit code 7: The repository changed during a round with a Freehand reviewer: A file changed or appeared, or HEAD moved. Touch nothing. Tell the owner what changed and ask with buttons how to go on. Run `mmr barrier` again once the owner has put the repository back, or with `--allow-changes` if the owner says the changes are their own.
   - A `Tell the owner` line under a pass, such as an effort or a tier that Freehand didn't keep: Pass it on in one line.
   - `stalled` or `timeout`, a second failure, or a third usage limit on one pass: The helper refuses another attempt. Ask the owner the same question, with its first three choices. Offer those three on a usage limit the owner doesn't want to wait out, too.
5. Triage (see Fixer rules), and write `triage.tsv` in the round folder with the Write tool. In a split round, the barrier writes `answers.md` in the round folder: Every part's answers, the `whole` pass included, with findings at nearby lines listed as likely duplicates. Triage from it, one row per merged finding across slices; `close` also merges rows with the same `loc` and summary. In Final, run `mmr ages` before you fix anything: It marks the late rows that Phases describes.
6. Fix accepted findings and run the affected tests. If the tests run in the background, name that task `Tests: Round <N> fix`. A failing test blocks the round, so a bad fix can't reach the next delta. Before you commit, read your own fix diff once the way a reviewer would, because fixes are the largest source of later rounds: Is each accepted finding fully fixed, do the callers and tests of what you changed still hold, and is there a comment no finding asked for? Then make one WIP commit.
7. Run `mmr close --tests "<exact test command>"`, or `--tests "none: docs only"`. With nothing accepted, omit `--tests`. If a test in that run fails for a reason this change didn't cause, such as one that already fails on the base, add `--known-failures "<which tests, and why>"`, and the report lists it. Never close with a failure the change caused. Follow the `Next:` line it prints.

`triage.tsv` is tab-separated, one row per merged finding, and can be omitted only if every reviewer answered "NO BLOCKING ISSUES.":

```
reviewers	sev	loc	status	summary	note
terra,opus	P1	src/a.py:42	accepted	Retry drops the last item	src/a.py: Keep the last item on retry
terra	P1	src/b.py:9	rejected	Null token crashes	Token is non-null: src/auth.py:30 returns early
```

- `loc` is `path:line` from the repo root. `close` dates each row with git blame on the lines around it: `before-branch`, `seen-in-full` (code a full Code sweep already reviewed) or `newer`. `mmr ages` shows these dates and changes nothing.
- `status` is `accepted`, `rejected`, or `open`. `open` is for what you would have fixed in the last allowed round of Code or Final, where a fix would go unreviewed, and for a late P1 in Final.
- `note` is what changed (accepted), the code-cited reason (rejected), or why it's left (open). Accepted and rejected notes feed the next prompt's fix list and ledger.
- Reject out-of-phase findings as "Out of phase".
- Reviewers can answer in any format, so read each answer yourself. The helper refuses only an empty answer and a garbled one, such as a run of random words. Finding counts are a best guess. An answer that opens or ends with "NO BLOCKING ISSUES." and has no P0/P1/P2 tags is clean at any length, and needs no row. Any other answer without tags counts as one finding: Add a row for what it raises, or one row with `sev` set to `-` if it raises nothing. `close` records no finding for a `-` row.

WIP commits: Message `WIP multimodel-review round <N>`, written to a file and passed with `git commit -F`, plus the session's attribution lines. Never push.

## Phases

1. **Code:** Round 1 is a full sweep of the diff vs the base. Sweep 2 follows a non-clean sweep 1. After that, another full sweep runs only if the last one accepted 2 or more P0/P1 on old code: code an earlier sweep reviewed (dated `seen-in-full`) or older than the branch (`before-branch`). There are at most 4 sweeps. From sweep 2 on, only GPT reviewers sweep. Then delta rounds check the fixes: Only the delta plus the fix list. `close` prints which comes next and why. Reviewers may open any file for context. In a delta round, outside the delta they report only P0, unless the delta causes the failure: Then the finding anchors to the delta line at its real severity. Few full sweeps come back clean, so Code usually converges on a delta round, which re-checked only the last fixes. The report says which happened.
2. **Cleanup (fixer only):** Runs before Docs so that any text written here gets a P2 review.
   - Docs: Update only docs made stale by this change. Trim, don't expand.
   - Tests: Delete only debugging or scaffolding tests and tests for removed code. Keep regression tests.
   - Run the full test suite, as a task named `Tests: Full suite` if it runs in the background. If it fails, fix it; if you can't with a small fix, stop and report.
   - Commit, then Write `cleanup.md` in the run folder: Each deletion with its reason, and the exact test command and result. `next --phase docs` refuses without it.
3. **Docs:** One full-diff round at P2, fix, then one delta round. If that delta round accepts a docs fix, `close` gives it one more Docs round from the spare rounds, once, when Final still fits under the hard stop. A fix in the last Docs round stands without a re-check, and the report lists it as unchecked. Then the phase ends.
4. **Final:** A check, not a fresh search. Round 1 reviews the code written since the last full Code sweep, plus its effects on callers, with all reviewers, P0/P1 only. If nothing changed since that sweep, `next` marks Final converged. A finding on code a full sweep already reviewed is late: Fix a late P0, and mark a late P1 `open` with a note, so the report lists it and Final doesn't loop. If another finding is accepted, fix it and run one delta round. If that still fails, mark it open; the helper stops the run.

## Convergence

- A round is clean when the fixer accepts no finding at the phase's severity. Findings rejected with a code-cited reason don't block.
- A phase converges at its first clean round.
- New evidence after Code converges (device or emulator run): Update the affected code or text once, commit, then run `mmr next --phase evidence --note "<what the run showed and what changed>"`, one delta round at P0/P1/P2. Code reopens only if a P0/P1 is accepted, and `close` says so. Final then runs again from its first round.
- At a phase cap or the hard stop: Stop and report what's left.

## Fixer rules

- Merge and dedupe, keeping every reviewer who raised a finding, so the stats stay honest. Verify each finding against the code; reject unverifiable ones with a one-line reason.
- Judge findings on the code alone, whoever raised it. You are a Claude model too, so hold Claude reviewers' findings to the same bar. Rejecting a finding raised by 2+ reviewers, or any P0, needs a specific code citation; the report lists these as disputed for the owner.
- Trace the scenario: When a finding depends on what a user or caller can do (a user picks X, an older version allowed Y, a caller passes Z), read the code that makes it reachable before you accept it: The picker, setting, import path or caller, or for an older version the commit or migration code. Read the reviewer's citation the same way. A search with no hits means unverified, not confirmed. A test that proves the mechanism, such as "this write fails", doesn't prove the scenario can happen. If you can't find that code, reject the finding with the note "Reachability unverified" and what you searched. For a P0, or a finding 2+ reviewers raised, ask the owner with buttons instead, because rejecting those needs a code citation.
- Project constraints: When `next` prints `Project constraints`, the repo's AGENTS.md or CLAUDE.md mentions a doc with `review-constraints` in its file name: The project's facts for reviewers, such as inputs its UI blocks. Read it before triage. Reject a finding whose scenario one of its facts rules out, and cite the doc's line in the note. A fact counts only while the code still does what it says: When the diff touches that code or the doc, or the finding is a P0 or 2+ reviewers raised it, read the code behind the fact and cite that instead. If code contradicts a fact, the code wins: Judge the finding on the code, and tell the owner in one line that the doc is wrong.
- Smallest fix. No refactors, no new features. Add a regression test only for real P0/P1 bugs.
- Fix chain: When `next` prints `Fix chain`, the last 3 Code fix rounds each accepted a P0/P1 in this review's own fixes, so patching isn't converging. If this round accepts another P0/P1 in that piece, rewrite the piece once instead of patching it again: One design that handles every case the prompt lists under `Fix chain`, with a test for each. The smallest-fix rule is lifted for that piece only. On the last allowed round, mark it `open` as usual.
- Write less prose: Prefer deleting or narrowing a wrong sentence over adding one. New comments are at most one line. Add no new doc sections during review.
- If a hook refuses a path, stop and report it to the owner. Never work around it, with a shell copy or any other way.
- Keep shell commands dcg-safe: Write files with the Write tool, and put no variables, globs or redirects to variable paths in commands.

## Done

Run this on convergence and on any stop.

1. Run `mmr archive` to archive every Codex chat, reruns included. Freehand sessions stay in Freehand's own session list.
2. Run `mmr report`. It prints the result, rounds per phase, the full sweeps and whether one came back clean, the late count, the reviewer table, open items, listed late P1s, disputed findings, fix chains, runner changes, docs fixes no round re-checked, test commands with any failures you named, and the squash command, and saves `report.md`.
3. Report to the owner, short and answer first: The result line, rounds per phase, whether a full sweep came back clean, open items, unchecked docs fixes, late count, exact validation commands and results.
4. Show the reviewer summary, inline. Every review ends with it, and it is always the helper's visual, so don't draw your own:
   - With `show_widget`: Call `read_me` once with modules `["interactive"]` if this session hasn't yet. Then run `mmr summary` and pass everything after its `Widget code:` line, unchanged, as `widget_code`, with title `multimodel_review_summary`. If the owner's message says the summary didn't load, run `mmr summary --offline` and show that instead.
   - In a terminal (no `show_widget`): Show the reviewer table from `mmr report` as it is.
   - It has one row per reviewer, the winner first: Findings raised, accepted, accepted alone (no other reviewer raised them), rejected, and average minutes per round.
   - Name your winner in one line. `mmr summary` marks the winner by the default rule, most accepted unique P0/P1. If you overrule it, say so and pass `--winner <name>`, since you're judging your own model too.
5. Leave the WIP commits in place, because evidence rounds need the delta range. Ask with a button whether to squash now, and run the squash from the report only on a yes. If the report offers no squash because merge commits came in during the review, ask the owner how to squash.

## Changing this skill

This folder is the public repo github.com/dknchris/multimodel-review. Commit each change, and push only when the owner says so. The picker's code is `assets/picker.js` and the summary's is `assets/summary.js`: `mmr picker` and `mmr summary` load them from the CDN only once their latest commit is pushed, and send them inline, which is slower, until then. Run `python3 tests/test_mmr.py` after every change. The README shows the picker as it opens and the summary of a sample run, in `assets/picker.png` and `assets/summary.png`. When either widget or the picker's defaults change, render its image again: `python3 scripts/widget_page.py picker <page.html>` (or `summary`) writes a standalone page, and a 712 px wide browser screenshot of it at 2x is the image.
