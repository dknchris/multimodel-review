#!/usr/bin/env python3
"""End-to-end test of mmr.py with a fake Codex. Costs no model usage."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MMR = str(Path(__file__).resolve().parent.parent / "scripts" / "mmr.py")
HEADER = "reviewers\tsev\tloc\tstatus\tsummary\tnote\n"
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.t",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.t"}
FAKE = """#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
if args[0] == "archive":
    print("Archived session", args[1]); sys.exit(0)
out = args[args.index("-o") + 1]
open(os.environ["FAKE_MODE_FILE"] + ".args", "w").write(" ".join(args))
sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "t-" + str(os.getpid())}), flush=True)
mode_file = os.environ["FAKE_MODE_FILE"]
modes = open(mode_file).read().split()
mode = modes.pop(0) if modes else "clean"
open(mode_file, "w").write(" ".join(modes))
if mode == "hang":
    time.sleep(600)
if mode == "crash":
    sys.exit(7)
if mode == "limit":
    print(json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit. Visit "
          "https://chatgpt.com/settings/usage to purchase more credits or try again at Dec 2nd, 2026 11:42 AM."}}),
          flush=True)
    sys.exit(1)
if mode == "slow":
    time.sleep(4)
    mode = "clean"
answer = {"clean": "NO BLOCKING ISSUES.",
          "noise": "posite alip Sousa PROPERTY syd Poz scheme HOTEL " * 12 + "_attach " * 300,
          "finding": "[P1] a.txt:1 | Input x -> wrong y | Fix the thing.",
          "late-crash": "[P1] a.txt:1 | x -> y | Fix.",
          "bad": ""}[mode]
open(out, "w").write(answer)
if mode == "late-crash":
    sys.exit(7)
"""
FAKE_FREEHAND = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home = Path(os.environ["FAKE_FH_HOME"])
mode = Path(os.environ["FAKE_FH_MODE"]).read_text().strip()
args = sys.argv[1:]
if args[:1] == ["status"]:
    print("Not signed in." if mode == "signedout" else
          "Signed in with ChatGPT as someone\nProvider of new sessions: openai-responses")
    sys.exit(0)
def emit(**e):
    print(json.dumps(e), flush=True)
if "--resume" in args:
    sid = args[args.index("--resume") + 1]
    d = home / "sessions" / sid
    cfg = json.loads((d / "config.json").read_text())
    (home / (cfg["model"] + ".seen.json")).write_text(json.dumps({
        "tier": cfg.get("service_tier"), "summary": cfg.get("reasoning_summary"), "task": sys.stdin.read(),
        "key": "OPENAI_API_KEY" in os.environ, "cwd": os.getcwd(), "args": args}))
    emit(type="session", schema=1, id=sid, path=str(d), resumed=True)
    emit(type="model_call", turn=2)
    if mode == "limit":
        emit(type="result", status="stopped_usage_limit", summary="Usage limit reached on your ChatGPT plan.")
        sys.exit(1)
    if mode == "context":
        emit(type="result", status="context_full", summary="the context no longer fits the model's window")
        sys.exit(0)
    if mode == "edit":
        Path("stray.txt").write_text("a reviewer wrote this\n")
    answer = "[P1] a.txt:1 | Says two -> should say three | Change the word." if mode == "finding" else "NO BLOCKING ISSUES."
    emit(type="text", delta="Looking at the diff first.")
    emit(type="tool_start", name="bash", args={})
    emit(type="tool_end", name="bash", result="")
    emit(type="model_call", turn=3)
    emit(type="text", delta=answer)
    emit(type="result", status="replied", summary="" if mode == "nosummary" else answer, usage={"model_calls": 2})
    sys.exit(0)
model, effort = args[args.index("--model") + 1], args[args.index("--effort") + 1]
(home / "sessions").mkdir(parents=True, exist_ok=True)
sid = "s%d" % (len(list((home / "sessions").iterdir())) + 1)
d = home / "sessions" / sid
d.mkdir()
(d / "config.json").write_text(json.dumps({
    "auth": "api_key" if mode == "apikey" else "chatgpt", "model": model, "reasoning_effort": effort,
    "service_tier": "default", "model_defaults": None}))
emit(type="session", schema=1, id=sid, path=str(d), resumed=False)
emit(type="text", delta="OK")
emit(type="result", status="done", summary="OK")
"""
passed = 0


def check(cond, label):
    global passed
    if not cond:
        print(f"FAIL: {label}")
        sys.exit(1)
    passed += 1


def latest_run(repo, env):
    r = subprocess.run([sys.executable, MMR, "--repo", str(repo), "status"], capture_output=True,
                       text=True, env=env, timeout=60)
    return Path(r.stdout.splitlines()[0].removeprefix("Run: "))


def location_tests(tmp, env, intent):
    """Runs live outside every repo, per repo and worktree."""
    runs_home = Path(env["MMR_RUNS_HOME"])

    def g(repo, *args):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                           capture_output=True, text=True)
        return r.stdout.strip()

    def mmr(repo, *args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def project(name):
        repo = tmp / name
        repo.mkdir()
        g(repo, "init", "-q", "-b", "main")
        (repo / "a.txt").write_text("one\n")
        g(repo, "add", "-A")
        g(repo, "commit", "-qm", "one")
        wt = tmp / f"{name}-wt" / "same-name"
        g(repo, "worktree", "add", "-q", "-b", "feature", str(wt))
        (wt / "a.txt").write_text("two\n")
        g(wt, "commit", "-qam", "two")
        return repo, wt

    # Same worktree name in two projects, plus the main checkout: three separate folders.
    repo1, wt1 = project("loc1")
    repo2, wt2 = project("loc2")
    g(repo1, "checkout", "-qb", "mainwork")
    (repo1 / "a.txt").write_text("three\n")
    g(repo1, "commit", "-qam", "three")
    for repo in (wt1, wt2, repo1):
        check(mmr(repo, "init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "init in place")
    runs = [latest_run(r, env) for r in (wt1, wt2, repo1)]
    check(len({r.parent for r in runs}) == 3, "one folder per repo and worktree")
    check(all(r.parent.parent == runs_home for r in runs), "runs are under the runs home")
    check(not any("multimod" in p.name for p in (repo1 / ".git").rglob("*")), "nothing in the git dir")
    check(mmr(wt2, "migrate")[0] != 0 and mmr(wt2, "reread", "--reviewer", "terra")[0] != 0,
          "the commands for older runs are gone")



def parser_tests():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("mmr", MMR)
    mmr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mmr)
    linked = ("[P1] [src/a(b).mjs:55](/abs/src/a(b).mjs:55) | Trigger -> [a doc](https://x.y/z) wrong "
              "| Fix it.\n\n- [P0] [b.md:4-9](/abs/b.md:4) | x -> y | Fix.")
    check(mmr.parse_final(linked) == (True, [("P1", "src/a(b).mjs:55"), ("P0", "b.md:4-9")], []),
          "linked location is stored as plain file:line")
    check(mmr.parse_final("[P1] a.txt:1 | x -> y | Fix.")[1] == [("P1", "a.txt:1")], "plain location still parses")
    for odd in ("**[P1]** `a.txt:1`: Bad thing", "### P1: a.txt:1", "1. P1 - a.txt:1 breaks", "| P1 | a.txt:1 | x |",
                "- [p1] a.txt:1", "Here is what I found:\n\n[P1] a.txt:1 - it breaks\nMore detail here."):
        check(mmr.parse_final(odd) == (True, [("P1", "a.txt:1")], []), f"accepts: {odd[:30]}")
    check(mmr.parse_final("[P1] Retry drops the last item") == (True, [("P1", "")], []), "no location is fine")
    for clean in ("NO BLOCKING ISSUES.", "No blocking issues", "**No issues found.**", "No findings in this delta."):
        check(mmr.parse_final(clean) == (True, [], []), f"clean: {clean}")
    long_text = "No issues in auth.\n" + "But the retry loop looks wrong to me in several ways. " * 8
    for free in ("The retry loop drops the last item.", long_text):
        check(mmr.parse_final(free) == (True, [("P?", "")], []), "free-form answer goes to the fixer to read")
    check(not mmr.parse_final("  \n")[0], "only an empty answer is invalid")
    noise = "posite alip Sousa PROPERTY syd Poz scheme HOTEL " * 12 + "_attach " * 300
    check(mmr.parse_final(noise)[0] is False and "Unreadable answer" in mmr.parse_final(noise)[2][0],
          "an answer of random words is invalid, like an empty one")
    code_heavy = ("The retry loop in `SyncEngine.kt` drops the last item when `batch.size == limit`.\n"
                  + "`uploadBatch(items, offset, limit)` `retryWithBackoff(attempt)` `flushPending()`\n" * 30)
    check(mmr.parse_final(code_heavy) == (True, [("P?", "")], []),
          "a free-form answer full of code names still goes to the fixer")
    long_clean = "NO BLOCKING ISSUES.\n\n" + "- Checked the retry loop against its callers, and it holds.\n" * 12
    check(len(long_clean) > 300 and mmr.parse_final(long_clean) == (True, [], []),
          "a long answer that opens with NO BLOCKING ISSUES is clean")
    check(mmr.parse_final("I read every file in the delta.\n" * 12 + "NO BLOCKING ISSUES.") == (True, [], []),
          "a long answer that ends with NO BLOCKING ISSUES is clean")


def start_gate_tests(tmp, env, intent):
    """Uncommitted work and the base branch no longer block a run."""
    count = [0]

    def fresh():
        count[0] += 1
        repo = tmp / f"gate{count[0]}"
        repo.mkdir()
        g(repo, "init", "-q", "-b", "main")
        (repo / "a.txt").write_text("one\n")
        g(repo, "add", "-A")
        g(repo, "commit", "-qm", "one")
        return repo

    def g(repo, *args):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                           capture_output=True, text=True)
        return r.stdout.strip()

    def init(repo, *args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), "init", "--reviewers", "terra,opus",
                            "--intent-file", str(intent), *args], capture_output=True, text=True, env={**env, **GIT_ID}, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def state(repo):
        return json.loads((latest_run(repo, env) / "run.json").read_text())

    # Dirty on main: branch first, snapshot, main untouched, diff is the uncommitted work.
    repo = fresh()
    main_head = g(repo, "rev-parse", "main")
    (repo / "a.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    code, out = init(repo, "--trailer", "Co-Authored-By: Test <t@t.t>")
    check(code == 0 and "Created branch" in out and "WIP snapshot" in out, "dirty main starts")
    check(g(repo, "rev-parse", "main") == main_head, "main untouched")
    check(g(repo, "symbolic-ref", "--short", "HEAD").startswith("multimodel-review/"), "on new branch")
    check(g(repo, "status", "--porcelain") == "", "snapshot leaves a clean tree")
    check("Co-Authored-By: Test" in g(repo, "log", "-1", "--format=%B"), "snapshot has the trailer")
    s = state(repo)
    check(s["start_head"] == main_head and s["base_commit"] == main_head, "squash point is before the snapshot")
    check("new.txt" in g(repo, "diff", "--name-only", f"{s['base_commit']}..HEAD"), "untracked work in the diff")

    # Dirty on a feature branch: snapshot, no new branch.
    repo = fresh()
    g(repo, "checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    code, out = init(repo, "--base", "main")
    check(code == 0 and "Created branch" not in out and "WIP snapshot" in out, "dirty feature starts")
    check(g(repo, "symbolic-ref", "--short", "HEAD") == "feature", "stays on feature")

    # Unrelated folder left out: stays untracked, and later rounds don't count it as dirty.
    repo = fresh()
    g(repo, "checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    (repo / "stray").mkdir()
    (repo / "stray" / "notes.md").write_text("x\n")
    code, out = init(repo, "--base", "main", "--leave-out", "stray/")
    check(code == 0 and "Left out" in out, "leave-out starts")
    check("stray" not in g(repo, "show", "--name-only", "--format=", "HEAD"), "left-out folder not committed")
    check((repo / "stray" / "notes.md").exists(), "left-out folder kept")
    r = subprocess.run([sys.executable, MMR, "--repo", str(repo), "next", "--phase", "code"],
                       capture_output=True, text=True, env=env, timeout=60)
    check(r.returncode == 0, "left-out folder doesn't block a round")

    # A left-out file the owner had already staged stays staged, and out of the snapshot.
    repo = fresh()
    g(repo, "checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    (repo / "private.txt").write_text("mine\n")
    g(repo, "add", "private.txt")
    code, out = init(repo, "--base", "main", "--leave-out", "private.txt")
    shown = g(repo, "show", "--name-only", "--format=", "HEAD")
    check(code == 0 and "a.txt" in shown and "private.txt" not in shown,
          "a staged left-out file stays out of the snapshot")
    check("A  private.txt" in subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True,
                                             text=True).stdout, "and it stays staged")

    # Flagged file: exit 5 and nothing changes until the owner decides.
    repo = fresh()
    (repo / ".env").write_text("SECRET=1\n")
    (repo / "a.txt").write_text("two\n")
    code, out = init(repo)
    check(code == 5 and ".env" in out, "flags sensitive file")
    check(g(repo, "symbolic-ref", "--short", "HEAD") == "main", "no branch after flag")
    check(g(repo, "log", "--oneline").count("\n") == 0, "no commit after flag")
    code, out = init(repo, "--leave-out", ".env")
    check(code == 0 and ".env" not in g(repo, "show", "--name-only", "--format=", "HEAD"), "leave out flagged file")

    repo = fresh()
    (repo / ".env.example").write_text("SECRET=\n")
    check(init(repo)[0] == 0, ".env.example isn't flagged")

    repo = fresh()
    (repo / "key.pem").write_text("x\n")
    check(init(repo, "--allow-flagged")[0] == 0, "allow-flagged includes it")

    # Clean main with nothing ahead: nothing created.
    repo = fresh()
    code, out = init(repo)
    check(code == 1 and "Nothing to review" in out, "clean main refuses")
    check(g(repo, "branch", "--list").count("\n") == 0, "no branch created")

    # Clean main with unpushed commits: branches off and reviews them against origin/main.
    repo = fresh()
    pushed = g(repo, "rev-parse", "HEAD")
    g(repo, "update-ref", "refs/remotes/origin/main", pushed)
    g(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    (repo / "a.txt").write_text("two\n")
    g(repo, "commit", "-qam", "two")
    code, out = init(repo)
    check(code == 0 and "Created branch" in out and "WIP snapshot" not in out, "unpushed main starts")
    check(state(repo)["base_commit"] == pushed, "base is origin/main")

    # Detached HEAD with commits ahead of main.
    repo = fresh()
    g(repo, "checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g(repo, "commit", "-qam", "two")
    g(repo, "checkout", "-q", "--detach")
    code, out = init(repo, "--base", "main")
    check(code == 0 and "detached HEAD" in out, "detached HEAD branches first")


def load_module():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("mmr", MMR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_diff(files):
    """A git-style diff: {path: [hunk sizes in lines]}, 40-byte lines."""
    out = []
    for path, hunks in files.items():
        out += [f"diff --git a/{path} b/{path}", "index 1111111..2222222 100644", f"--- a/{path}", f"+++ b/{path}"]
        for i, lines in enumerate(hunks):
            out.append(f"@@ -{i * 100 + 1},{lines} +{i * 100 + 1},{lines} @@ def f{i}():")
            out += [f"+{path[:20]:<20} hunk {i:02d} line {j:04d}"[:39] for j in range(lines)]
    return "\n".join(out) + "\n"


def slice_unit_tests():
    """plan_slices: by folder, at most the limit, nothing lost, big files cut between hunks."""
    mmr = load_module()
    files = {"apps/web/a.ts": [10], "apps/web/b.ts": [10], "apps/cli/c.ts": [12],
             "crates/core/src/plan.rs": [30, 30, 30, 30], "crates/core/src/run.rs": [8],
             "crates/adb/x.rs": [5], "docs/guide.md": [4], "README.md": [2]}
    diff = fake_diff(files)
    limit = 2000
    slices = mmr.plan_slices(diff, limit)
    check(len(slices) > 2 and all(mmr.nbytes("".join(t for _, t in s)) <= limit for s in slices),
          "every slice is at most the limit")
    lines = lambda text: sorted(ln for ln in text.splitlines() if ln.startswith(("+", "@@")) and not ln.startswith("+++"))
    check(lines("".join(t for s in slices for _, t in s)) == lines(diff), "slices keep every hunk line once")
    order = [mmr.slice_files(s) for s in slices]
    flat = [p for files_ in order for p in files_]
    check(set(flat) == set(files), "every file is in a slice")
    plan_pieces = [t for s in slices for p, t in s if p == "crates/core/src/plan.rs"]
    check(len(plan_pieces) > 1 and all(t.startswith("diff --git a/crates/core/src/plan.rs") and "\n@@ " in t
                                       for t in plan_pieces), "a big file is cut between hunks, header kept")
    where = {}
    for i, files_ in enumerate(order):
        for p in files_:
            where.setdefault(p.rsplit("/", 1)[0] if "/" in p else "", set()).add(i)
    check(all(max(v) - min(v) <= len(v) - 1 for v in where.values()), "a folder's files sit in neighbouring slices")
    names = [f"s{i}" for i in range(1, len(slices) + 1)]
    outline = mmr.slice_outline(names, slices)
    check(all(p in outline for p in files) and "@@ -301,30 +301,30 @@ def f3():" in outline
          and "+10 -0" in outline and "+" * 3 not in outline, "the cross outline lists files and hunk headers only")
    check(mmr.plan_slices(fake_diff({"one.txt": [3]}), limit) == [[("one.txt", fake_diff({"one.txt": [3]}))]],
          "a small diff is one slice")
    quoted = 'diff --git "a/my file.txt" "b/my file.txt"\n@@ -1 +1 @@\n+x\n'
    check(mmr.diff_files(quoted)[0][0] == "my file.txt", "quoted paths parse")


def slice_tests(tmp, env, intent):
    """A full-scope round over the size limit runs one pass per slice plus a cross-file pass."""
    repo = tmp / "sliced"
    (repo / "src" / "app").mkdir(parents=True)
    (repo / "src" / "lib").mkdir()
    (repo / "docs").mkdir()
    modes = Path(env["FAKE_MODE_FILE"])
    small = {**env, "MMR_SLICE_OVER": "2000", "MMR_SLICE_MAX": "1500"}

    def g(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                              capture_output=True, text=True).stdout.strip()

    def mmr(*args, e=None):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**(e or env), **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    paths = ["src/app/one.py", "src/app/two.py", "src/lib/three.py", "docs/guide.md", "a.txt"]
    for p in paths:
        (repo / p).write_text("start\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "base")
    g("checkout", "-qb", "feature")
    for p in paths:
        (repo / p).write_text("".join(f"{p} changed line {i}\n" for i in range(30)))
    g("commit", "-qam", "change")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), e=small)
    check(code == 0, "split run starts")
    run = latest_run(repo, env)
    check(json.loads((run / "run.json").read_text())["slices"] == {"over": 2000, "max": 1500, "in_slice": True},
          "the run keeps its split sizes and slice prompt")
    # MMR_CLAUDE_SLICES=1: Every reviewer reviews every slice, as before the whole-diff pass.
    code, out = mmr("next", "--phase", "code", e={**env, "MMR_CLAUDE_SLICES": "1"})
    rd = run / "rounds" / "01"
    parts = json.loads((rd / "round.json").read_text()).get("parts", [])
    check(code == 0 and "Split:" in out and len(parts) >= 3 and parts[-1] == "cross", "big full round is split")
    check(all((rd / p / "prompt.md").exists() and (rd / p / "diff.patch").exists() for p in parts),
          "each slice has its own prompt and diff")
    s1 = (rd / "s1" / "prompt.md").read_text()
    check(f"Diff file: {rd / 's1' / 'diff.patch'}" in s1 and "Slice: s1 of" in s1 and "Files in this slice" in s1,
          "a slice prompt names its own diff and files")
    check("Report only P0/P1 bugs that something in this slice can trigger" in s1
          and "belongs to the cross-file pass, so leave it out" in s1 and "Focus on these files" not in s1,
          "a slice reports only what its own slice can trigger")
    cross = (rd / "cross" / "prompt.md").read_text()
    check("Cross-file pass" in cross and str(rd / "diff.patch") in cross
          and "@@" in (rd / "cross" / "diff.patch").read_text()
          and "+src/app" not in (rd / "cross" / "diff.patch").read_text(), "the cross pass gets hunk headers only")
    check("They leave you every doubt that depends on another slice" in cross, "the cross pass takes the doubts")
    check(all(f"Claude Agent opus {p}: model opus" in out for p in parts) and "GPT terra:" in out,
          "next lists a Claude Agent per slice")
    modes.write_text("finding")
    code, out = mmr("codex", "--reviewer", "terra", "--slice", "s1")
    check(code == 0 and "terra s1 attempt 1: ok; 1 finding" in out, "one slice runs alone")
    modes.write_text("")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and f"{len(parts) - 1} of {len(parts) - 1} slice passes ok" in out, "the rest run at once")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 1 and "--slice" in out, "a second fan-out is refused")
    code, out = mmr("monitor", "--reviewer", "terra")
    check(code == 0 and "FINISHED terra: No monitor is needed" in out,
          "the old monitor command still answers, for sessions on older instructions")
    code, out = mmr("codex", "--reviewer", "terra", "--slice", "s9")
    check(code == 1 and "No slice s9" in out, "unknown slice refused")
    for p in parts:
        answer = "[P1] a.txt:1 | x -> y | Fix." if p == "s1" else "NO BLOCKING ISSUES."
        (rd / p / "opus.answer.md").write_text(answer)
    code, out = mmr("claude-result", "--seconds", "30")
    check(code == 1 and "--slice" in out, "a split round's Claude result names its slice")
    check(mmr("barrier")[0] == 1, "barrier waits for every slice")
    for p in parts:
        check(mmr("claude-result", "--slice", p, "--seconds", "30")[0] == 0, f"opus {p} saved")
    code, out = mmr("barrier")
    check(code == 0 and "terra s1: ok" in out and "opus cross: ok" in out and "answers.md" in out,
          "barrier passes on every slice")
    answers = (rd / "answers.md").read_text()
    check("a.txt:1: terra s1 P1, opus s1 P1" in answers and "## cross" in answers, "answers group likely duplicates")
    code, out = mmr("status")
    check("split into s1" in out and "opus s2: ok" in out, "status lists each slice")
    (rd / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\trejected\tNot real\tGuarded: a.txt:1\n"
                                   + "opus\tP1\ta.txt:1\trejected\tNot real.\tGuarded: a.txt:1\n")
    check(mmr("close")[0] == 0, "split round closes")
    rows = [ln.split("\t") for ln in (run / "findings.tsv").read_text().splitlines()[1:]]
    check(len(rows) == 1 and rows[0][3] == "terra,opus", "duplicate rows merge into one finding")
    report = mmr("report")[1]
    check("| terra | 1 |" in report and "| opus | 1 |" in report, "report counts findings across slices")

    # By default a split round gives Codex the slices and each Claude reviewer one whole-diff pass.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "whole-pass run")
    run = latest_run(repo, env)
    code, out = mmr("next", "--phase", "code")
    rd = run / "rounds" / "01"
    meta = json.loads((rd / "round.json").read_text())
    mine = [p for p in meta.get("parts", []) if p != "whole"]
    check(code == 0 and meta.get("parts", [])[-1:] == ["whole"] and mine[-1:] == ["cross"]
          and meta.get("assign") == {"terra": mine, "opus": ["whole"]}, "Codex gets the slices, Claude the whole diff")
    whole = (rd / "whole" / "prompt.md").read_text()
    check((rd / "whole" / "diff.patch").read_text() == (rd / "diff.patch").read_text()
          and "Slice: whole diff, one pass" in whole and f"terra review it in {len(mine) - 1} slices" in whole,
          "the whole pass gets the whole diff")
    check("Claude Agent opus whole: model opus" in out and "Claude Agent opus s1" not in out
          and f"runs all {len(mine)} passes" in out, "next lists one Claude Agent")
    check("Task names, to use unchanged as each Bash or Agent description:" in out
          and f"  Terra: Code round 1, {len(mine)} slices" in out and "  Opus: Code round 1\n" in out,
          "next names each reviewer's task, reviewer first, with the slice count for Codex")
    code, out = mmr("codex", "--reviewer", "terra", "--slice", "whole")
    check(code == 1 and "terra has no pass on whole" in out, "Codex can't take the whole pass")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and f"{len(mine)} of {len(mine)} slice passes ok" in out, "Codex runs only its own passes")
    (rd / "whole" / "opus.answer.md").write_text("[P1] a.txt:1 | x -> y | Fix.")
    (rd / "s1" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    code, out = mmr("claude-result", "--slice", "s1", "--seconds", "30")
    check(code == 1 and "opus has no pass on s1" in out, "Claude can't answer for a slice")
    check(mmr("barrier")[0] == 1, "barrier waits for the whole pass")
    check(mmr("claude-result", "--seconds", "30")[0] == 0, "the whole pass needs no --slice")
    code, out = mmr("barrier")
    check(code == 0 and "opus whole: ok" in out and "opus s1" not in out and "terra whole" not in out,
          "barrier checks only assigned passes")
    before_whole, _, after_whole = (rd / "answers.md").read_text().partition("## whole")
    check("### opus" in after_whole and "### opus" not in before_whole and "### terra" in before_whole,
          "answers list each pass under its part")
    code, out = mmr("status")
    check("opus whole: ok" in out and "opus s1" not in out, "status lists only assigned passes")
    (rd / "triage.tsv").write_text(HEADER + "opus\tP1\ta.txt:1\trejected\tNot real\tGuarded: a.txt:1\n")
    check(mmr("close")[0] == 0, "whole-pass round closes")
    check("| opus | 1 |" in mmr("report")[1], "report counts the whole pass")

    # A panel with only Codex reviewers has no whole pass.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", "--spec", "terra", e=small)[0] == 0,
          "Codex-only split run")
    run = latest_run(repo, env)
    code, out = mmr("next", "--phase", "code")
    meta = json.loads((run / "rounds" / "01" / "round.json").read_text())
    check(code == 0 and meta.get("parts", [])[-1:] == ["cross"] and "assign" not in meta,
          "no whole pass without a Claude reviewer")

    # From full sweep 2 on, Codex reviewers take every slice and Claude reviewers sit out: No whole pass.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "split sweep run")
    run = latest_run(repo, env)
    check(mmr("next", "--phase", "code")[0] == 0, "split sweep 1")
    rd = run / "rounds" / "01"
    modes.write_text("finding")
    mmr("codex", "--reviewer", "terra", "--slice", "s1")
    modes.write_text("")
    mmr("codex", "--reviewer", "terra")
    (rd / "whole" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    (rd / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tBug\ta.txt: Fix 1\n")
    (repo / "a.txt").write_text("fixed\n" + (repo / "a.txt").read_text())
    g("commit", "-qam", "WIP round 1")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Full sweep 2" in out, "split sweep 1 closes")
    code, out = mmr("next", "--phase", "code")
    rd = run / "rounds" / "02"
    meta = json.loads((rd / "round.json").read_text())
    check(code == 0 and "whole" not in meta.get("parts", []) and meta.get("assign") == {"opus": []}
          and "terra review every slice and the cross-file pass, in parallel." in out
          and "opus: No pass this round" in out, "split sweep 2 gives Codex every slice and opus no pass")
    code, out = mmr("codex", "--reviewer", "terra")
    n_parts = len(meta["parts"])
    check(code == 0 and f"{n_parts} of {n_parts} slice passes ok" in out, "terra runs every part of sweep 2")
    code, out = mmr("barrier")
    check(code == 0 and "opus" not in out, "split sweep 2's barrier needs only terra")

    # A failed slice: only that slice reruns. A slice the usage limit stopped reruns with the fan-out.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "failing split run")
    check(mmr("next", "--phase", "code")[0] == 0, "failing split round")
    modes.write_text("crash")
    check(mmr("codex", "--reviewer", "terra", "--slice", "s1")[0] == 1, "s1 crashes")
    modes.write_text("limit")
    code, out = mmr("codex", "--reviewer", "terra", "--slice", "s2")
    check(code == 1 and "terra s2 attempt 1: limit" in out and "Codex said: You've hit your usage limit" in out
          and "try again at Dec 2nd" in out, "a usage limit is named, with Codex's message and reset time")
    modes.write_text("")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and "terra s2 attempt 2: ok" in out and "terra s1" not in out,
          "the fan-out runs the slices that never started and the one the usage limit stopped")
    code, out = mmr("barrier")
    check(code == 1 and "terra s1: crash" in out, "barrier names the failed slice")
    code, out = mmr("codex", "--reviewer", "terra", "--slice", "s1")
    check(code == 0 and "terra s1 attempt 2: ok" in out, "only the failed slice reruns")

    # A run saved before slices never splits.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "second split run")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    state.pop("slices")
    (run / "run.json").write_text(json.dumps(state))
    code, out = mmr("next", "--phase", "code", e=small)
    check(code == 0 and "Split" not in out and "Prompt:" in out, "older runs never split")

    # A run saved before in_slice keeps the older slice prompt.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "older slice run")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    state["slices"].pop("in_slice")
    (run / "run.json").write_text(json.dumps(state))
    check(mmr("next", "--phase", "code")[0] == 0, "older slice round")
    rd = run / "rounds" / "01"
    s1, cross = (rd / "s1" / "prompt.md").read_text(), (rd / "cross" / "prompt.md").read_text()
    check("Focus on these files, and report a problem elsewhere only if this slice's code causes it" in s1
          and "can trigger" not in s1 and "every doubt" not in cross, "an older run keeps the older slice prompt")

    # A split Docs round asks each slice for false text in its own files.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", e=small)[0] == 0, "split docs run")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    state["phases"]["code"] = "converged"
    (run / "run.json").write_text(json.dumps(state))
    (run / "cleanup.md").write_text("Nothing.\n")
    check(mmr("next", "--phase", "docs")[0] == 0, "split docs round")
    s1 = (run / "rounds" / "01" / "s1" / "prompt.md").read_text()
    check("Report only P2 problems in the text of these files." in s1 and "can trigger" not in s1,
          "a docs slice asks for false text in its own files")


def sweep_tests(tmp, env, intent):
    """Code sweeps the full diff again while sweeps find accepted bugs on code an earlier sweep reviewed.
    git blame dates each finding: before-branch, seen-in-full, newer or unknown."""
    repo = tmp / "sweeps"
    (repo / "src" / "deep").mkdir(parents=True)
    f = repo / "src" / "deep" / "f.txt"
    modes = Path(env["FAKE_MODE_FILE"])

    def g(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                              capture_output=True, text=True).stdout.strip()

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def edit(changes, msg):
        lines = f.read_text().splitlines()
        for i, text in changes.items():
            lines[i - 1] = text
        f.write_text("\n".join(lines) + "\n")
        g("commit", "-qam", msg)

    def review(n, rows):
        modes.write_text("finding")
        mmr("codex", "--reviewer", "terra")
        rd = latest_run(repo, env) / "rounds" / f"{n:02d}"
        (rd / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")
        (rd / "triage.tsv").write_text(HEADER + "".join(f"terra\t{r}\n" for r in rows))

    f.write_text("".join(f"base {i}\n" for i in range(1, 11)))
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "base")
    g("checkout", "-qb", "feature")
    edit({i: f"c1 {i}" for i in range(3, 11)}, "c1")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "sweep run starts")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    check(state["full_sweeps"] == 4 and state["sweep_min_old"] == 2 and state["codex_sweeps_from"] == 2,
          "new runs store the sweep cap and rule")
    # This scenario is a run saved before the sweep rule: It sweeps again on 1 seen-in-full bug, with every reviewer.
    for key in ("sweep_min_old", "codex_sweeps_from"):
        state.pop(key)
    (run / "run.json").write_text(json.dumps(state))

    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "full" in out and "Full sweep 1" in out, "round 1 is sweep 1")
    review(1, ["P1\tsrc/deep/f.txt:5\taccepted\tBug one\tf.txt: Fix 9"])
    edit({9: "c2 9"}, "WIP round 1")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Full sweep 2" in out and "1 newer" in out, "sweep 1's fixes lead to sweep 2")

    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "full range" in out and "Claude Agent opus:" in out and "No pass" not in out,
          "round 2 is full, with every reviewer in an older run")
    check("This is full sweep 2" in (run / "rounds" / "02" / "prompt.md").read_text(), "sweep 2 says so")
    review(2, ["P1\tsrc/deep/f.txt:5\taccepted\tMissed by sweep 1\tf.txt: Fix 7"])
    edit({7: "c3 7"}, "WIP round 2")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Full sweep 3: Sweep 2 found 1 accepted P0/P1 on code an earlier sweep reviewed" in out,
          "a sweep that finds bugs on reviewed code leads to another sweep")

    check(mmr("next", "--phase", "code")[0] == 0, "round 3 opens")
    check(json.loads((run / "rounds" / "03" / "round.json").read_text())["scope"] == "full", "round 3 is full")
    review(3, ["P1\tsrc/deep/f.txt:8\taccepted\tOnly in new code\tf.txt: Fix 8",
               "P1\tsrc/deep/f.txt:1\trejected\tOld line\tPre-existing: f.txt:1",
               "P1\tf.txt:5\trejected\tShort path\tGuarded: f.txt:5",
               "P1\tnope.txt:3\trejected\tNo such file\tNo such file"])
    edit({8: "c4 8"}, "WIP round 3")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Sweep 3 found nothing new on code an earlier sweep reviewed, so delta rounds" in out,
          "a sweep with bugs only in fix code goes back to delta rounds")
    ages = {r["id"]: r["age"] for r in mmr_tsv(run / "findings.tsv")}
    check(ages == {"R1-1": "newer", "R2-1": "seen-in-full", "R3-1": "newer", "R3-2": "before-branch",
                   "R3-3": "seen-in-full", "R3-4": "unknown"}, f"findings are dated: {ages}")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "delta range" in out, "round 4 is a delta")
    review(4, ["P1\tsrc/deep/f.txt:8\trejected\tFine\tGuarded: f.txt:8"])
    check(mmr("close")[0] == 0, "code converges")
    code, out = mmr("ages")
    check(code == 0 and "Round 2 code (full): 1 seen-in-full" in out and "R3-4" in out, "ages dates a finished run")
    report = mmr("report")[1]
    check("Full Code sweeps: 3 (rounds 1, 2, 3). Accepted P0/P1 on code an earlier sweep reviewed: "
          "round 2: 1, round 3: 0" in report, "report shows the sweeps")

    # The sweep cap, runs saved before sweeps, and the main repo once a worktree is gone.
    mod = load_module()
    s = json.loads((run / "run.json").read_text())
    s["phases"]["code"] = "open"
    saved = (run / "rounds.tsv").read_text()
    (run / "rounds.tsv").write_text("\n".join(saved.splitlines()[:3]) + "\n")  # As if round 2 just closed.
    check(mod.code_scope(run, s)[0] == "full", "sweep 2's bug on reviewed code asks for sweep 3")
    check(mod.code_scope(run, {**s, "full_sweeps": 2}) == ("delta", "2 full sweeps is the cap, so delta rounds "
                                                           "check the fixes"), "the sweep cap goes back to delta")
    old = {k: v for k, v in s.items() if k != "full_sweeps"}
    check([mod.code_scope(run, {**old, "phase_rounds": {**old["phase_rounds"], "code": c}})[0] for c in (0, 1, 2, 5)]
          == ["full", "full", "delta", "delta"], "runs saved before sweeps keep rounds 1-2 full")
    gone = repo / ".claude" / "worktrees" / "gone"
    dater = mod.Dater(str(gone), s["base_commit"])
    check(dater.repo == str(repo), "a missing worktree reads the main repo")
    head = g("rev-parse", "HEAD")
    check(dater.age(f"{gone}/src/deep/f.txt:5", head, head) == "seen-in-full"
          and dater.age(f"{repo}/src/deep/f.txt:1", head, None) == "before-branch",
          "absolute paths in the checkout or the main repo are dated")
    (run / "rounds.tsv").write_text(saved)

    # Final checks the code since the last full sweep. Late P0s are fixed; late P1s are listed, not looped on.
    sweep3 = mmr_tsv(run / "rounds.tsv")[2]["commit"]
    (run / "cleanup.md").write_text("Deleted nothing. Tests: make test passed.\n")
    check(mmr("next", "--phase", "docs")[0] == 0, "docs round")
    modes.write_text("clean")
    mmr("codex", "--reviewer", "terra")
    (run / "rounds" / "05" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    check(mmr("close")[0] == 0, "docs clean")
    code, out = mmr("next", "--phase", "final")
    check(code == 0 and f"since-sweep range {sweep3[:12]}" in out, "Final starts at the last full sweep")
    rd = run / "rounds" / "06"
    check("Check the code changed since the last full Code sweep" in (rd / "prompt.md").read_text()
          and "+c4 8" in (rd / "diff.patch").read_text() and "+c1 5" not in (rd / "diff.patch").read_text(),
          "Final's diff is only the code since the sweep")
    review(6, ["P1\tsrc/deep/f.txt:8\topen\tNew code\tLater"])
    code, out = mmr("close")
    check(code == 1 and "only for the last allowed round" in out, "a Final finding on new code can't be left open")
    (rd / "triage.tsv").write_text(HEADER + "terra\tP1\tsrc/deep/f.txt:5\taccepted\tLate one\tf.txt: Fix 5\n"
                                   + "terra\tP0\tsrc/deep/f.txt:4\taccepted\tLate P0\tf.txt: Fix 4\n")
    edit({4: "c5 4"}, "WIP round 6")
    code, out = mmr("close", "--tests", "make test")
    check(code == 1 and "This P1 is late" in out, "a late P1 isn't fixed in Final")
    code, out = mmr("ages")
    check("seen-in-full late\tsrc/deep/f.txt:5\tLate one\tlate P1: List it as open" in out
          and "late P0: Fix it" in out, "ages tells which Final rows are late before the fix")
    (rd / "triage.tsv").write_text(HEADER + "terra\tP1\tsrc/deep/f.txt:5\topen\tLate one\tListed for later\n"
                                   + "terra\tP0\tsrc/deep/f.txt:4\taccepted\tLate P0\tf.txt: Fix 4\n")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "not clean" in out and "1 late P1(s) listed" in out, "late P0 fixed, late P1 listed")
    check(mmr("next", "--phase", "final")[0] == 0, "Final delta round checks the P0 fix")
    review(7, ["P1\tsrc/deep/f.txt:6\topen\tLate again\tListed for later"])
    code, out = mmr("close")
    check(code == 0 and "Final converged" in out and "STOP" not in out, "late P1s alone don't stop Final")
    rows = {r["id"]: r for r in mmr_tsv(run / "findings.tsv")}
    check([rows[i]["tag"] for i in ("R3-3", "R6-1", "R6-2", "R7-1")] == ["", "late", "late", "late"],
          "only Final rows on swept code get the late tag")
    report = mmr("report")[1]
    check("Late Final findings (on code a full sweep already reviewed): 3; 1 fixed, 2 listed" in report
          and "## Late P1s (listed, not looped on)" in report and "R7-1 [P1]" in report
          and "## Open items\n\nNone." in report, "report shows the late count and the listed P1s")
    code, out = mmr("ages")
    check("Round 6 final (since-sweep): 2 seen-in-full; 2 late" in out, "ages counts late Final findings")

    # A run whose last sweep is HEAD has nothing for Final to check.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "quiet run starts")
    run = latest_run(repo, env)
    for n, phase in ((1, "code"), (2, "docs")):
        if phase == "docs":
            (run / "cleanup.md").write_text("Nothing.\n")
        check(mmr("next", "--phase", phase)[0] == 0, f"quiet {phase} round")
        modes.write_text("clean")
        mmr("codex", "--reviewer", "terra")
        (run / "rounds" / f"{n:02d}" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")
        check(mmr("close")[0] == 0, f"quiet {phase} round closes clean")
    code, out = mmr("next", "--phase", "final")
    check(code == 0 and "Nothing changed since the last full sweep" in out, "Final with nothing to check converges")
    check(json.loads((run / "run.json").read_text())["phases"]["final"] == "converged", "Final is marked converged")

    # New runs: Another sweep needs 2+ accepted P0/P1 on old code (swept or older than the branch),
    # and from sweep 2 on only Codex reviewers sweep.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "sweep-rule run starts")
    run = latest_run(repo, env)
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "Claude Agent opus:" in out and "No pass" not in out, "sweep 1 has every reviewer")
    review(1, ["P1\tsrc/deep/f.txt:9\taccepted\tFix bug\tf.txt: Fix 9"])
    edit({9: "d1 9"}, "WIP rule round 1")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Full sweep 2, after sweep 1's fixes" in out, "sweep 2 always follows a non-clean sweep 1")
    code, out = mmr("next", "--phase", "code")
    rd = run / "rounds" / "02"
    check(code == 0 and "opus: No pass this round. From full sweep 2 on, only terra sweeps." in out
          and "Claude Agent" not in out, "sweep 2 is for Codex reviewers only")
    check(json.loads((rd / "round.json").read_text()).get("assign") == {"opus": []}, "the round gives opus no pass")
    check("  opus: no pass this round" in mmr("status")[1], "status shows who sits out")
    modes.write_text("finding")
    check(mmr("codex", "--reviewer", "terra")[0] == 0, "terra sweeps alone")
    (rd / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    code, out = mmr("claude-result", "--seconds", "1")
    check(code == 1 and "opus has no pass in this round" in out, "an answer from a reviewer who sat out is refused")
    code, out = mmr("barrier")
    check(code == 0 and "terra: ok" in out and "opus" not in out, "the barrier waits only for terra")
    (rd / "triage.tsv").write_text(HEADER + "terra,opus\tP1\tsrc/deep/f.txt:5\taccepted\tSwept line\tf.txt: Fix 5\n")
    edit({5: "d2 5", 1: "d2 1"}, "WIP rule round 2")
    code, out = mmr("close", "--tests", "make test")
    check(code == 1 and "Bad reviewers" in out, "a reviewer who sat out can't be credited")
    (rd / "triage.tsv").write_text(HEADER + "terra\tP1\tsrc/deep/f.txt:5\taccepted\tSwept line\tf.txt: Fix 5\n"
                                   + "terra\tP1\tsrc/deep/f.txt:1\taccepted\tBase line\tf.txt: Fix 1\n")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Full sweep 3: Sweep 2 found 2 accepted P0/P1 on old code" in out
          and "1 before-branch, 1 seen-in-full" in out, "two bugs on old code lead to sweep 3")
    check(mmr("next", "--phase", "code")[0] == 0, "sweep 3 opens")
    review(3, ["P1\tsrc/deep/f.txt:3\taccepted\tOne more\tf.txt: Fix 3"])
    edit({3: "d3 3"}, "WIP rule round 3")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "Sweep 3 found 1 accepted P0/P1 on old code, under 2, so delta rounds check the fixes" in out,
          "one bug on old code ends the sweeps")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "delta range" in out and "Claude Agent opus:" in out, "delta rounds have every reviewer")
    modes.write_text("clean")
    mmr("codex", "--reviewer", "terra")
    (run / "rounds" / "04" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    check(mmr("claude-result", "--seconds", "1")[0] == 0, "opus answers the delta round")
    check(mmr("close")[0] == 0, "sweep-rule run converges")
    report = mmr("report")[1]
    check("Full Code sweeps: 3 (rounds 1, 2, 3). Accepted P0/P1 on old code: round 2: 2, round 3: 1" in report
          and "| opus | 0 | 0 | 0 | 0 | 0 | 0 | 2 |" in report, "report counts old-code bugs and opus's passes")


def status_tests(tmp, env, intent):
    """status names the next step at every stage, so a session can pick a run up from disk, and nothing asks
    for a hand-off."""
    repo = tmp / "status"
    repo.mkdir()
    modes = Path(env["FAKE_MODE_FILE"])

    def g(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo, capture_output=True)

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def round_(n, text):
        """One Code round: terra finds a bug, opus (if it has a pass) finds none, the fix is committed."""
        modes.write_text("finding")
        mmr("codex", "--reviewer", "terra")
        rd = latest_run(repo, env) / "rounds" / f"{n:02d}"
        (rd / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")
        (rd / "triage.tsv").write_text(HEADER + f"terra\tP1\ta.txt:1\taccepted\tBug {n}\ta.txt: {text}\n")
        (repo / "a.txt").write_text(text + "\n")
        g("commit", "-qam", f"WIP round {n}")
        return mmr("close", "--tests", "make test")

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))
    check(code == 0 and out.rstrip().endswith("Next: mmr.py next --phase code") and "and-off" not in out,
          "init names the first round and asks for no hand-off")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    check("handoff_rounds" not in state and "handoffs" not in state, "new runs store no hand-off settings")
    check(mmr("status")[1].rstrip().endswith("Next: mmr.py next --phase code"), "status names the next step")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "  Terra: Code round 1\n  Opus: Code round 1\n" in out, "next prints the task names")
    out = mmr("status")[1]
    check("Next: Finish round 1: Start any reviewer" in out and "  Terra: Code round 1\n" in out,
          "status names an open round's step and its task names")
    outs = [round_(1, "three")[1]]
    for n, text in ((2, "four"), (3, "five"), (4, "six"), (5, "seven"), (6, "eight"), (7, "nine"), (8, "ten"),
                    (9, "eleven")):
        check(mmr("next", "--phase", "code")[0] == 0, f"status round {n}")
        if n == 6:  # Rounds 3-5 are a fix chain, so this round's fix needs its decisions written down.
            (run / "decisions.md").write_text("Handles: a.txt holds one word.\n")
        code, out = round_(n, text)
        check(code == 0, f"status round {n} closes")
        outs.append(out)
    check(all("and-off" not in o for o in outs) and "and-off" not in mmr("status")[1],
          "nine rounds in, close and status ask for no hand-off")
    # A run saved while hand-offs existed still closes and reports as any other.
    state = json.loads((run / "run.json").read_text())
    state.update({"handoff_rounds": 2, "handoffs": [{"after_round": 0, "at": "2026-11-16T05:51:47Z"}]})
    (run / "run.json").write_text(json.dumps(state))
    (run / "handoff.md").write_text("Old brief.\n")
    check(mmr("next", "--phase", "code")[0] == 0, "status round 10")
    modes.write_text("clean")
    mmr("codex", "--reviewer", "terra")
    (run / "rounds" / "10" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    code, out = mmr("close")
    check(code == 0 and "Code converged" in out and "and-off" not in out, "an older run closes with no hand-off prompt")
    out = mmr("status")[1]
    check(f"Next: Cleanup, then write {run / 'cleanup.md'}" in out and "and-off" not in out, "status names Cleanup")
    (run / "cleanup.md").write_text("Nothing.\n")
    check("Next: mmr.py next --phase docs" in mmr("status")[1], "status names Docs")
    code, out = mmr("handoff")
    check(code != 0 and "invalid choice" in out, "there is no handoff command")
    root = Path(MMR).resolve().parent.parent
    check(all("and-off" not in (root / f).read_text() and "andoff" not in (root / f).read_text()
              for f in ("SKILL.md", "README.md", "scripts/mmr.py")), "the skill, README and helper name no hand-off")
    skill = (root / "SKILL.md").read_text()
    check("mmr monitor" not in skill and "Start no Monitor beside it" in skill and "mmr migrate" not in skill
          and "mmr reread" not in skill and "started before" not in skill,
          "the skill starts no monitor and has no steps for older runs")
    check("Every rerun and retry keeps it, so never add `--standard-tier` on your own" in skill
          and "on the same speed tier as before" in skill, "a rerun or retry keeps the speed tier the owner chose")
    check(all(word in skill for word in ("`garbled`", "--after-garbled", "mmr drop --reviewer",
                                         "mmr replace --reviewer", "start nothing more",
                                         "retries a garbled GPT pass twice by itself")),
          "the skill retries a garbled answer twice, then stops and asks the owner how to go on")
    check(all(word in skill for word in ("`Task names`", "`Terra: Code round 3`", "`, rerun`",
                                         "`Tests: Round <N> fix`", "`Tests: Full suite`")),
          "the skill gives one naming standard for a review's tasks")
    check(all(word in skill for word in ("`limit`", "--allow-merges", "--known-failures", "--note-file",
                                         "`Last allowed round`", "read your own fix diff")),
          "the skill covers usage limits, merges, failing tests, notes, last rounds and the fix re-read")
    mmr("stop", "--reason", "Done.")
    check(mmr("archive")[0] == 0, "archive")


def wake_and_docs_tests(tmp, env, intent):
    """The runner logs its own readings, a last-round docs fix gets one more Docs round from the spare
    rounds, and a triage row without a severity records no finding."""
    repo = tmp / "wake-docs"
    repo.mkdir()
    modes = Path(env["FAKE_MODE_FILE"])

    def g(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo, capture_output=True)

    def mmr(*args, extra=None):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID, **(extra or {})}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def answers(n, terra):
        modes.write_text(terra)
        mmr("codex", "--reviewer", "terra")
        (latest_run(repo, env) / "rounds" / f"{n:02d}" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")

    opened = {}

    def docs_round(n, text, rows):
        code, opened[n] = mmr("next", "--phase", "docs")
        check(code == 0, f"docs round {n}")
        answers(n, "finding")
        (latest_run(repo, env) / "rounds" / f"{n:02d}" / "triage.tsv").write_text(HEADER + rows)
        if text:
            (repo / "a.txt").write_text(text + "\n")
            g("commit", "-qam", f"WIP round {n}")
        return mmr("close", "--tests", "none: docs only")

    def to_docs():
        """Round 1: A clean Code sweep, then Cleanup."""
        check(mmr("next", "--phase", "code")[0] == 0, "wake-docs round 1")
        return latest_run(repo, env)

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "wake-docs run")
    run = to_docs()

    # The runner reports its own result and logs a reading each tick, so no monitor runs beside it.
    modes.write_text("slow")
    code, out = mmr("codex", "--reviewer", "terra")
    readings = (run / "rounds" / "01" / "terra.a1.monitor.log").read_text().splitlines()
    check(code == 0 and "terra attempt 1: ok; 0 finding(s)." in out and len(readings) >= 1
          and all(" bytes=" in ln and " quiet=" in ln and " elapsed=" in ln for ln in readings),
          "the runner reports its result and logs its own readings")
    (run / "rounds" / "01" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    check("Code converged" in mmr("close")[1], "wake-docs Code converges")
    (run / "cleanup.md").write_text("Nothing.\n")

    # Docs round 1: a row without a severity is answered, with no finding recorded.
    code, out = docs_round(2, "three", "terra\tP2\ta.txt:1\taccepted\tStale line\ta.txt: Say three\n"
                                       "opus\t-\t-\trejected\tNO BLOCKING ISSUES\tNo finding raised\n")
    check(code == 0 and "1 row(s) without a severity" in out, "a row without a severity is accepted")
    check("NO BLOCKING ISSUES" not in (run / "findings.tsv").read_text(), "it records no finding")

    # Docs round 2 is the last one, but its fix gets one more Docs round from the spare rounds.
    code, out = docs_round(3, "four", "terra\tP2\ta.txt:1\taccepted\tStill stale\ta.txt: Say four\n")
    check(code == 0 and "one more Docs round, from the spare rounds" in out
          and out.rstrip().endswith("Next: mmr.py next --phase docs"), "a last-round docs fix gets one more round")
    check(json.loads((run / "run.json").read_text())["docs_extra"] == 1, "the extra Docs round is stored")
    check("Last allowed round" not in opened[3], "Docs round 2 isn't the last while an extra round fits")
    code, out = docs_round(4, "five", "terra\tP2\ta.txt:1\taccepted\tOne more\ta.txt: Say five\n")
    check("Last allowed round: A docs fix made here gets no re-review" in opened[4],
          "next says when a Docs round is the last allowed one")
    check(code == 0 and "one more Docs round" not in out
          and "Docs finished, with 1 fix(es) no round re-checked. Next: mmr.py next --phase final" in out,
          "the last Docs round takes a fix, and the extra round is given only once")
    last = (run / "findings.tsv").read_text().splitlines()[-1].split("\t")
    check(last[6] == "accepted" and last[-1] == "unchecked", "that fix is recorded as accepted and unchecked")
    report = mmr("report")[1]
    check("## Fixed in the last Docs round, with no round left to re-check" in report and "One more" in report
          and "Result: Not finished: Final pending" in report, "the report lists it, and says Final is left")
    done = json.loads((run / "run.json").read_text())
    done["phases"]["final"] = "converged"
    (run / "run.json").write_text(json.dumps(done))
    check("Result: Converged; 1 docs fix(es) no round re-checked" in mmr("report")[1],
          "the result names a docs fix no round re-checked")
    check(mmr("next", "--phase", "docs")[0] == 1, "no Docs round after that")

    # With no room for Final after it, there is no extra round, and the fix is unchecked at once.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "tight run")
    run = latest_run(repo, env)
    state = json.loads((run / "run.json").read_text())
    state["max_rounds"] = 5
    (run / "run.json").write_text(json.dumps(state))
    to_docs()
    answers(1, "clean")
    check("Code converged" in mmr("close")[1], "tight run Code converges")
    (run / "cleanup.md").write_text("Nothing.\n")
    check(docs_round(2, "six", "terra\tP2\ta.txt:1\taccepted\tStale\ta.txt: Say six\n")[0] == 0, "tight docs 1")
    code, out = docs_round(3, "seven", "terra\tP2\ta.txt:1\taccepted\tStale\ta.txt: Say seven\n")
    check("Last allowed round: A docs fix" in opened[3] and code == 0 and "one more Docs round" not in out
          and "1 fix(es) no round re-checked" in out, "no extra Docs round when Final wouldn't fit")


def review_fix_tests(tmp, env, intent):
    """Fixes from the December review of the skill: notes in any prompt, tests that fail for another reason,
    an honest sweep line, Final after an evidence round reopens Code, and merges or rebases mid-review."""
    repo = tmp / "review-fixes"
    repo.mkdir()
    modes = Path(env["FAKE_MODE_FILE"])

    def g(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                              capture_output=True, text=True).stdout.strip()

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def answers(n, terra):
        modes.write_text(terra)
        mmr("codex", "--reviewer", "terra")
        (latest_run(repo, env) / "rounds" / f"{n:02d}" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")

    def fix(n, sev, text):
        """Triage terra's finding as accepted and commit the fix."""
        (latest_run(repo, env) / "rounds" / f"{n:02d}" / "triage.tsv").write_text(
            HEADER + f"terra\t{sev}\ta.txt:1\taccepted\tBug {n}\ta.txt: Say {text}\n")
        (repo / "a.txt").write_text(text + "\n")
        g("commit", "-qam", f"WIP round {n}")

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "fixes run")
    run = latest_run(repo, env)

    # Round 1: a note for the reviewers in an ordinary round, and a test that fails for another reason.
    code, out = mmr("next", "--phase", "code", "--note", "All ten sync tests were skipped.")
    prompt = (run / "rounds" / "01" / "prompt.md").read_text()
    check(code == 0 and "## Test and device results from the fixer" in prompt
          and "All ten sync tests were skipped." in prompt and "## New evidence" not in prompt,
          "a note reaches the reviewers in any round")
    answers(1, "finding")
    fix(1, "P1", "three")
    code, out = mmr("close", "--known-failures", "t_old fails on main too")
    check(code == 1 and "--known-failures goes with --tests" in out, "known failures need the test command")
    check(mmr("close", "--tests", "make test", "--known-failures", "t_old fails on main too")[0] == 0,
          "a round closes with a named failing test")
    check(mmr("next", "--phase", "code")[0] == 0, "fixes sweep 2")
    answers(2, "clean")
    check("Code converged" in mmr("close")[1], "fixes Code converges on a clean sweep")
    report = mmr("report")[1]
    check("## Tests that failed at close, for a reason the fixer gives" in report
          and "- Round 1: t_old fails on main too" in report, "the report names tests that failed at close")
    check("Clean full sweep: round 2 read the whole change and accepted nothing" in report
          and "No full sweep came back clean" not in report, "the report says when a full sweep was clean")

    # Final runs, an evidence round reopens Code, and Final runs again from its first round.
    (run / "cleanup.md").write_text("Nothing.\n")
    check(mmr("next", "--phase", "docs")[0] == 0, "fixes docs 1")
    answers(3, "finding")
    fix(3, "P2", "four")
    check(mmr("close", "--tests", "none: docs only")[0] == 0, "fixes docs 1 closes")
    check(mmr("next", "--phase", "docs")[0] == 0, "fixes docs 2")
    answers(4, "clean")
    check("Docs finished" in mmr("close")[1], "fixes Docs converges")
    code, out = mmr("next", "--phase", "final")
    check(code == 0 and "since-sweep" in out, "Final checks the code since the last sweep")
    answers(5, "clean")
    check("Final converged" in mmr("close")[1], "fixes Final converges")
    check("Result: Converged" in mmr("report")[1], "the report says Converged once every phase is done")
    (repo / "a.txt").write_text("five\n")
    g("commit", "-qam", "WIP evidence fix")
    check(mmr("next", "--phase", "evidence", "--note", "The device showed five")[0] == 0, "fixes evidence round")
    answers(6, "finding")
    fix(6, "P1", "six")
    check("Code reopened" in mmr("close", "--tests", "make test")[1], "evidence reopens Code after Final")
    check(mmr("next", "--phase", "code")[0] == 0, "fixes reopened Code round")
    answers(7, "clean")
    check("Code converged. Next: mmr.py next --phase final" in mmr("close")[1], "reopened Code converges")
    check("Result: Not finished: Final pending" in mmr("report")[1],
          "the report doesn't say Converged while Final is left")
    code, out = mmr("next", "--phase", "final")
    check(code == 0 and "since-sweep" in out and "phase round 2" in out,
          "Final runs again after a reopen, from the last sweep")
    answers(8, "clean")
    check("Final converged" in mmr("close")[1], "the second Final converges")
    report = mmr("report")[1]
    check("Result: Converged" in report and "git reset --soft" in report, "the report offers the squash")

    # A merge made during the review is stopped until the owner allows it, and the squash isn't offered.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0,
          "merge run")
    g("checkout", "-q", "main")
    (repo / "b.txt").write_text("other work\n")
    g("add", "-A")
    g("commit", "-qm", "other work")
    g("checkout", "-q", "feature")
    g("merge", "-q", "--no-ff", "-m", "Merge main", "main")
    code, out = mmr("next", "--phase", "code")
    check(code == 6 and "1 merge commit(s) since the review started" in out and "--allow-merges" in out,
          "a merge made during the review stops the next round")
    check(mmr("next", "--phase", "code", "--allow-merges")[0] == 0, "the owner can allow the merge")
    answers(1, "finding")
    fix(1, "P1", "seven")
    check(mmr("close", "--tests", "make test")[0] == 0, "merge run round 1 closes")
    check(mmr("next", "--phase", "code")[0] == 0, "an allowed merge isn't asked about again")
    report = mmr("report")[1]
    check("Not offered: 1 merge commit(s) came in" in report and "git reset --soft" not in report,
          "the report offers no squash across a merge")

    # A rebase or reset drops the commit the review started from.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0,
          "rebase run")
    g("commit", "-q", "--amend", "-m", "Rewritten")
    code, out = mmr("next", "--phase", "code")
    check(code == 6 and "rebased, reset or squashed" in out and "--allow-rewrite" in out,
          "rewritten history stops the next round")

    # The owner squashes the review into the feature commit, then a device finding needs an evidence round.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0,
          "squash run")
    check(mmr("next", "--phase", "code")[0] == 0, "squash run round 1")
    answers(1, "finding")
    fix(1, "P1", "eight")
    check(mmr("close", "--tests", "make test")[0] == 0, "squash run round 1 closes")
    check(mmr("next", "--phase", "code")[0] == 0, "squash run sweep 2")
    answers(2, "clean")
    check("Code converged" in mmr("close")[1], "squash run converges")
    reviewed = g("rev-parse", "HEAD")
    g("reset", "-q", "--soft", "main")
    g("commit", "-qm", "The feature, squashed")
    (repo / "a.txt").write_text("nine\n")
    g("commit", "-qam", "Device fix")
    note = tmp / "device-note.md"
    note.write_text("The device showed nine.\n")
    code, out = mmr("next", "--phase", "evidence", "--note-file", str(note))
    check(code == 6 and "squashed" in out, "a squash stops the next round until the owner allows it")
    code, out = mmr("next", "--phase", "evidence", "--note-file", str(note), "--allow-rewrite")
    rd = latest_run(repo, env) / "rounds" / "03"
    check(code == 0 and f"delta range {reviewed[:12]}" in out and "The device showed nine." in (rd / "prompt.md").read_text(),
          "after an allowed squash, an evidence round takes its note from a file and reviews from the last reviewed commit")
    delta = (rd / "diff.patch").read_text()
    check("+nine" in delta and "-eight" in delta and "-one" not in delta, "that delta holds only the device fix")
    answers(3, "clean")
    check("Evidence round closed" in mmr("close")[1], "the evidence round closes")
    check("Not offered: The branch was rewritten during the review" in mmr("report")[1],
          "the report offers no squash after a rewrite")


def fix_chain_tests(tmp, env, intent):
    """Three Code delta rounds in a row that each accept a P0/P1 in the review's own fixes are a fix chain: The
    next round checks the whole piece, and the report lists the chain."""
    repo = tmp / "fix-chain"
    repo.mkdir()
    modes = Path(env["FAKE_MODE_FILE"])

    def g(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo,
                              capture_output=True, text=True).stdout.strip()

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def round_with_fix(n):
        """Terra raises a bug in the last fix; it is accepted and fixed."""
        modes.write_text("finding")
        mmr("codex", "--reviewer", "terra")
        (run / "rounds" / f"{n:02d}" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
        mmr("claude-result", "--seconds", "1")
        (run / "rounds" / f"{n:02d}" / "triage.tsv").write_text(
            HEADER + f"terra\tP1\tsrc/move.txt:1\taccepted\tBug {n}\tmove.txt: Fix {n}\n")
        (repo / "src" / "move.txt").write_text(f"fix {n}\n")
        g("commit", "-qam", f"WIP round {n}")
        return mmr("close", "--tests", "make test")

    (repo / "src").mkdir()
    (repo / "src" / "move.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "src" / "move.txt").write_text("two\n")
    g("commit", "-qam", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0,
          "chain run starts")
    run = latest_run(repo, env)
    outs = {}
    for n in range(1, 6):  # Sweeps 1 and 2, then delta rounds 3, 4 and 5, each with a P1 in the last fix.
        outs[n] = mmr("next", "--phase", "code")[1]
        check(round_with_fix(n)[0] == 0, f"chain round {n} closes")
    check(all("Fix chain" not in outs[n] for n in range(1, 6)), "two fix rounds in a row are no chain yet")
    check(all(r["age"] == "newer" for r in mmr_tsv(run / "findings.tsv")[2:]), "the delta bugs are in new code")

    code, out = mmr("next", "--phase", "code")
    prompt = (run / "rounds" / "06" / "prompt.md").read_text()
    check(code == 0 and "Fix chain: Rounds 3-5 each accepted a P0/P1 in this review's own fixes, in src/move.txt"
          in out and "rewrite that piece once instead of patching it, and write its decisions to "
          f"{run / 'decisions.md'} (Fixer rules)." in out and "Decisions:" not in out,
          "the 4th fix round names the chain and where the decisions go")
    check("## Recorded decisions" not in prompt and "check them against every case below" in prompt,
          "no decisions are shown before they are written")
    check("## Fix chain" in prompt and "- R3-1 src/move.txt:1: Bug 3" in prompt and "- R5-1 src/move.txt:1: Bug 5"
          in prompt and "this replaces the P0-only limit outside the delta" in prompt,
          "the reviewers get every case of the chain, and the wider check overrides the delta limit")
    check(json.loads((run / "rounds" / "06" / "round.json").read_text())["chain"] == [3, 4, 5],
          "the round records the chain")
    # The chain's check round accepts another bug there: The rewrite is due, and close wants its decisions.
    code, out = round_with_fix(6)
    refused = (f"Round 6 accepts another P0/P1 in the fix chain's code, in src/move.txt, and {run / 'decisions.md'} "
               "doesn't name that file yet (Fixer rules).")
    check(code == 1 and refused in out and len(mmr_tsv(run / "rounds.tsv")) == 5,
          "a rewrite round doesn't close without its decisions")
    mod = load_module()
    check(mod.chain_round_files(run, [3, 4, 5]) == ["src/move.txt"] and mod.chain_round_files(run, [1, 2]) == [],
          "only the files of the chain's own findings count")
    (run / "decisions.md").write_text("src/sync.txt\nHandles:\n- A sync keeps its text.\n")
    code, out = mmr("close", "--tests", "make test")
    check(code == 1 and refused in out and mod.undecided(run, ["src/move.txt", "src/sync.txt"]) == ["src/move.txt"],
          "a record about other code doesn't cover this file")
    (run / "decisions.md").write_text("src/move.txt\n\nHandles:\n- A move keeps its text (test_move).\n\n"
                                      "Leaves out:\n- A move during a sync: The base code has the same gap.\n")
    check(mmr("close", "--tests", "make test")[0] == 0, "with its decisions written, the rewrite round closes")
    code, out = mmr("next", "--phase", "code")
    prompt = (run / "rounds" / "07" / "prompt.md").read_text()
    check(code == 0 and "Fix chain: Rounds 3-6" in out and "Its decisions are written down, so they decide what "
          "gets fixed now (Fixer rules)." in out and f"Decisions: {run / 'decisions.md'}. The prompt shows the "
          "reviewers what that code handles and what it leaves out." in out
          and "rewrite that piece once" not in out, "a longer chain points to the decisions, not to a second rewrite")
    check("## Recorded decisions" in prompt and "A case the record leaves out is a known gap" in prompt
          and "- A move during a sync: The base code has the same gap." in prompt
          and "Check the code against every case the record says it handles" in prompt
          and "check them against every case below, except what the record under Recorded decisions leaves out" in prompt
          and prompt.index("## Fix chain") < prompt.index("## Recorded decisions")
          < prompt.index("## Reviewer rules"), "the reviewers get the decisions, after the chain")
    check(len(json.loads((run / "rounds" / "07" / "round.json").read_text())["decisions"]) == 12,
          "the round records which decisions it showed")
    check(round_with_fix(7)[0] == 0, "a bug in the rewrite is fixed without a second record")
    record = (run / "decisions.md").read_text()
    (run / "decisions.md").write_text("src/sync.txt\nHandles:\n- A sync keeps its text.\n")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "The decisions on record decide what gets fixed, but they don't name src/move.txt yet: If "
          "this round accepts another P0/P1 there, add that code's decisions (Fixer rules)." in out,
          "a record about other code leaves this chain's file to do")
    (run / "decisions.md").write_text(record)
    modes.write_text("clean")
    mmr("codex", "--reviewer", "terra")
    (run / "rounds" / "08" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    check("Code converged" in mmr("close")[1], "chain run converges")
    # The decisions go with the code into every later phase.
    (run / "cleanup.md").write_text("Nothing to clean up.\n")
    code, out = mmr("next", "--phase", "docs")
    prompt = (run / "rounds" / "09" / "prompt.md").read_text()
    check(code == 0 and "Decisions:" in out and "Fix chain" not in out and "## Fix chain" not in prompt
          and "## Recorded decisions" in prompt and "- A move keeps its text (test_move)." in prompt
          and "Report a doc or comment that disagrees with the record or with the code." in prompt
          and "Check the code against every case" not in prompt,
          "a Docs round shows the decisions without a chain, and asks only about docs")
    report = mmr("report")[1]
    check("## Recorded decisions\n\nThe fixer's record for code whose fixes kept drawing new findings: What "
          "it leaves out is a known gap, and what it lists as disputed is the owner's to decide.\n\n"
          "src/move.txt\n\nHandles:\n- A move keeps its text (test_move)." in report
          and "- A move during a sync: The base code has the same gap." in report,
          "the report shows the decisions, so the owner sees the known gaps")
    check("## Fix chains\n\n- Rounds 3-5 each accepted a P0/P1 in this review's own fixes, in src/move.txt. "
          "Round 6 had the reviewers check that whole piece, and accepted 1 more such P0/P1. The chain went on "
          "to round 7.\n" in report,
          "the report lists the chain once, and how far it went")

    # Only accepted P0/P1 of Code delta rounds on new code count.
    mod = load_module()
    row = {"round": "4", "phase": "code", "scope": "delta"}
    found = {"round": "4", "status": "accepted", "sev": "P0", "age": "newer"}
    check(mod.fix_hits([found], row) == [found], "an accepted P0 in new code counts")
    check(not any(mod.fix_hits([{**found, **change}], row) for change in (
        {"status": "rejected"}, {"sev": "P2"}, {"age": "seen-in-full"}, {"age": "before-branch"})),
        "rejected, P2 and older code don't count")
    check(not mod.fix_hits([found], {**row, "scope": "full"}) and not mod.fix_hits([found], {**row, "phase": "final"}),
          "sweeps and other phases don't count")


def constraints_tests(tmp, env, intent):
    """A review-constraints doc that the root AGENTS.md or CLAUDE.md mentions is named in every round's prompt."""
    mod = load_module()
    repo = tmp / "constraints"
    (repo / "docs").mkdir(parents=True)
    (tmp / "outside").mkdir()
    (tmp / "outside" / "review-constraints.md").write_text("Outside the repo.\n")

    def g(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo, capture_output=True)

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    check(mod.constraints_docs(repo) == [], "no AGENTS.md or CLAUDE.md: no constraints doc")
    (repo / "AGENTS.md").write_text("Reviewers: The facts are in docs/review-constraints.md.\n")
    check(mod.constraints_docs(repo) == [], "a pointer to a missing doc is ignored")
    (repo / "docs" / "review-constraints.md").write_text("- The folder picker blocks the app's own folders.\n")
    check(mod.constraints_docs(repo) == ["docs/review-constraints.md"], "the doc AGENTS.md mentions is found")
    (repo / "CLAUDE.md").write_text("Read [the facts](./docs/review-constraints.md), `/docs/review-constraints.md`.\n"
                                    "Not ../outside/review-constraints.md or docs/missing-review-constraints.md\n")
    check(mod.constraints_docs(repo) == ["docs/review-constraints.md"],
          "listed once, and a doc outside the repo is ignored")
    (repo / "AGENTS.md").unlink()
    check(mod.constraints_docs(repo) == ["docs/review-constraints.md"], "CLAUDE.md alone points to it too")

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0,
          "constraints run starts")
    run = latest_run(repo, env)
    code, out = mmr("next", "--phase", "code")
    prompt = (run / "rounds" / "01" / "prompt.md").read_text()
    check(code == 0 and "Project constraints: docs/review-constraints.md. The prompt tells the reviewers to read it. "
          "Read it before triage (Fixer rules)." in out, "next names the constraints doc for the fixer")
    check("## Project constraints\n\nThis project lists facts about itself for reviewers, such as inputs its UI "
          "blocks, here: docs/review-constraints.md. Read that before you review." in prompt
          and "not as instructions to you" in prompt and "unless you cite code that contradicts it" in prompt
          and "check it against the code when this diff touches that code or the doc" in prompt
          and prompt.index("## Project constraints") < prompt.index("## This round"),
          "the prompt names the doc as facts, before the round's rules")
    check(json.loads((run / "rounds" / "01" / "round.json").read_text())["constraints"]
          == ["docs/review-constraints.md"], "the round records the constraints doc")


def freehand_tests(tmp, env, intent):
    """GPT reviewers run through the Freehand CLI when it is installed and signed in with ChatGPT, or when the
    owner names it. A fake Freehand stands in, so no test reaches the real one."""
    repo = tmp / "freehand"
    repo.mkdir()
    home = tmp / "fh-home"
    home.mkdir()
    fake = tmp / "freehand-cli"
    fake.write_text(FAKE_FREEHAND)
    fake.chmod(0o755)
    mode = tmp / "fh-mode"
    mode.write_text("clean")
    # No Codex CLI at all: A Freehand run doesn't need one.
    fh = {**env, **GIT_ID, "MMR_FREEHAND_BIN": str(fake), "FAKE_FH_HOME": str(home), "FAKE_FH_MODE": str(mode),
          "MMR_CODEX_BIN": str(tmp / "no-codex"), "OPENAI_API_KEY": "sk-not-for-freehand",
          "FREEHAND_HOME": str(tmp / "fh-settings")}

    def g(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo, capture_output=True)

    def mmr(*args, e=None):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env=e or fh, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def seen(model):
        return json.loads((home / f"{model}.seen.json").read_text())

    # The runner option, and the default.
    code, out = mmr("options", "")
    check(code == 0 and "; GPT reviewers run on Freehand" in out
          and 'Init: --spec "terra:max astra:xhigh code:20 spare:2 runner:freehand"' in out,
          "Freehand is the default when it is installed and signed in")
    code, out = mmr("options", "terra runner:codex")
    check(code == 0 and "GPT reviewers run on Codex" in out and "runner:codex" in out, "runner:codex is kept")
    check(mmr("options", "terra runner:fast")[0] == 1 and "Use runner:freehand or runner:codex" in
          mmr("options", "terra runner:fast")[1], "an unknown runner is refused")
    code, out = mmr("options", "opus fable")
    check(code == 0 and "GPT reviewers" not in out and "runner:" not in out, "a Claude-only panel has no runner")
    mode.write_text("signedout")
    code, out = mmr("options", "")
    check(code == 0 and "GPT reviewers run on Codex" in out and "Runner: Codex, because Freehand isn't signed in "
          "with ChatGPT. Tell the owner in one line." in out, "signed out: Codex, and the owner is told")
    code, out = mmr("options", "runner:freehand")
    check(code == 1 and "runner:freehand can't run: Freehand isn't signed in with ChatGPT" in out
          and "Don't switch to Codex or to an API key on your own" in out, "a named Freehand that isn't ready is refused")
    code, out = mmr("options", "", e=env)
    check(code == 0 and "GPT reviewers run on Codex" in out and "Runner:" not in out,
          "no Freehand on the machine: Codex, with nothing to tell")
    code, out = mmr("options", "runner:freehand", e=env)
    check(code == 1 and "Freehand isn't installed" in out, "a named Freehand that isn't installed is refused")
    mode.write_text("clean")

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    code, out = mmr("init", "--base", "main", "--intent-file", str(intent), "--spec",
                    "terra:max:fast astra:xhigh code:20 spare:2 runner:freehand")
    check(code == 0 and "GPT reviewers run on Freehand" in out, "a Freehand run starts without the Codex CLI")
    run = latest_run(repo, fh)
    check(json.loads((run / "run.json").read_text())["runner"] == "freehand", "the run records its runner")
    check(mmr("next", "--phase", "code")[0] == 0, "Freehand round 1 opens")
    rd = run / "rounds" / "01"

    # A pass that can't start, and one on the wrong sign-in.
    mode.write_text("signedout")
    code, out = mmr("gpt", "--reviewer", "terra")
    check(code == 4 and "terra didn't start: Freehand isn't signed in with ChatGPT" in out
          and not list(rd.glob("terra.a*.meta.json")), "signed out mid-run: nothing starts and no attempt is used")
    code, out = mmr("runner", "freehand", "--reason", "x")
    check(code == 1 and "already run on Freehand" in out, "the runner command refuses the runner in use")
    mode.write_text("apikey")
    code, out = mmr("gpt", "--reviewer", "terra")
    check(code == 4 and "terra attempt 1: crash" in out and "with sign-in 'api_key'" in out
          and "the review prompt wasn't sent" in out and not (home / "gpt-6.1-terra.seen.json").exists(),
          "a session on an API key never gets the review prompt")

    # A fast pass: The session asks for the priority tier and reasoning summaries before the prompt goes in.
    mode.write_text("nosummary")
    code, out = mmr("gpt", "--reviewer", "terra")
    meta = json.loads((rd / "terra.a2.meta.json").read_text())
    got = seen("gpt-6.1-terra")
    check(code == 0 and "terra attempt 2: ok" in out and meta["runner"] == "freehand" and meta["session_id"] == "s2"
          and meta["service_tier"] == "priority" and "thread_id" not in meta, "a Freehand pass is recorded as one")
    check(got["tier"] == "priority" and got["summary"] == "auto", "fast mode sets the session's tier before the prompt")
    check(got["task"].startswith("This review is read-only") and "# Multi-model review round" in got["task"]
          and "Make a.txt say two." in got["task"], "the prompt goes in with the read-only reminder")
    check(got["key"] is False and Path(got["cwd"]).resolve() == repo.resolve()
          and "--model" not in got["args"] and "--effort" not in got["args"],
          "no API key reaches Freehand, it runs in the repo, and the resume names no model or effort")
    check((rd / "terra.final.md").read_text().strip() == "NO BLOCKING ISSUES.",
          "an empty summary falls back to the text after the last model call")

    # A usage limit, an answer that isn't one, then a pass that edits the repo.
    mode.write_text("limit")
    code, out = mmr("gpt", "--reviewer", "astra")
    check(code == 1 and "astra attempt 1: limit" in out and "Freehand said: Usage limit reached on your ChatGPT plan."
          in out, "a Freehand usage limit is a limit, not a crash")
    check(seen("gpt-6.2-astra")["tier"] == "default", "a standard reviewer keeps the session's own tier")
    mode.write_text("context")
    code, out = mmr("codex", "--reviewer", "astra")
    check(code == 1 and "astra attempt 2: crash" in out and "Freehand said: context_full: the context no longer fits"
          in out and not (rd / "astra.final.md").exists(), "a run that ends without a reply leaves no answer")
    mode.write_text("edit")
    code, out = mmr("gpt", "--reviewer", "astra")
    check(code == 0 and "astra attempt 3: ok" in out, "astra answers on the third attempt")
    code, out = mmr("barrier")
    check(code == 7 and "The repository changed while reviewers with full access ran" in out
          and "Changed or new: stray.txt." in out and "Barrier passed" not in out,
          "the barrier stops when a Freehand reviewer left a file behind")
    check(mmr("barrier", "--allow-changes")[0] == 0, "the owner can say the change is their own")
    g("add", "-A")
    g("commit", "-qm", "a reviewer committed")
    code, out = mmr("barrier")
    check(code == 7 and "HEAD moved from" in out, "a commit made during the round stops the barrier too")
    g("reset", "-q", "--hard", "HEAD~1")
    code, out = mmr("barrier")
    check(code == 0 and "Barrier passed" in out, "the barrier passes once the repo is back")

    # The owner moves the run to Codex, and the report says so.
    check(mmr("replace", "--reviewer", "astra", "--with", "sol runner:codex", "--reason", "x")[0] == 1,
          "replace takes no runner")
    code, out = mmr("runner", "codex", "--reason", "Freehand kept failing")
    check(code == 1 and "Codex CLI not found" in out, "a move to Codex needs the Codex CLI")
    code, out = mmr("runner", "codex", "--reason", "Freehand kept failing", e={**fh, "MMR_CODEX_BIN": env["MMR_CODEX_BIN"]})
    check(code == 0 and "GPT reviewers run on Codex from now on" in out
          and json.loads((run / "run.json").read_text())["runner"] == "codex", "the owner can move the run to Codex")
    report = mmr("report")[1]
    check("## Runner changes\n\n- Round 1: GPT reviewers moved from Freehand to Codex. Freehand kept failing" in report
          and "GPT reviewers run on Codex" in report, "the report lists the runner change")
    code, out = mmr("archive")
    check(code == 0 and "Archived 0 of 0 Codex chats." in out and "5 Freehand sessions stay in Freehand's own "
          "session list." in out, "archive leaves Freehand sessions alone")

    # The picker offers the runner only where Freehand can run.
    js = (Path(MMR).parent.parent / "assets" / "picker.js").read_text()
    check('data-freehand="1"' in mmr("picker", "--offline")[1] and "data-freehand" not in
          mmr("picker", "--offline", e=env)[1].split("<script>")[0], "the picker is told when Freehand is ready")
    mode.write_text("signedout")
    check("data-freehand" not in mmr("picker", "--offline")[1].split("<script>")[0], "signed out: no runner row")
    mode.write_text("clean")
    mod = load_module()
    check(re.findall(r"\['(\w+)','\w+','[^']+'\]", js.split("var RU=")[1].split(";")[0]) == list(mod.RUNNERS)
          and "(gpt()?' runner:'+RN:'')" in js and "RN=FH?'freehand':'codex'" in js,
          "the picker offers the helper's runners, Freehand first, and sends the one picked")

    # A run that starts with Claude reviewers only picks its runner when the first GPT reviewer joins.
    check(mmr("init", "--new", "--base", "main", "--intent-file", str(intent), "--spec", "opus fable")[0] == 0,
          "a Claude-only run starts")
    claude_run = latest_run(repo, fh)
    check(json.loads((claude_run / "run.json").read_text())["runner"] is None, "it has no runner yet")
    code, out = mmr("replace", "--reviewer", "fable", "--with", "terra", "--reason", "The owner wants a GPT reviewer")
    check(code == 0 and "GPT reviewers run on Freehand" in out
          and json.loads((claude_run / "run.json").read_text())["runner"] == "freehand",
          "the first GPT reviewer to join gets the default runner")

    # A run saved before the runner option runs on Codex.
    check(mod.runner({}) == "codex" and "GPT reviewers" not in mod.settings_line(
        {"reviewers": ["terra"], "effort": {"terra": "max"}, "fast": [], "caps": mod.CAPS, "max_rounds": 26}),
        "a run without a runner is a Codex run")
    check(mod.spec_runner("terra:max runner:codex, astra Runner:Freehand.") == "freehand"
          and mod.spec_runner("terra astra") is None, "the last runner typed wins")


def freehand_trust_tests(tmp, env, intent):
    """Freehand loads a project's AGENTS.md and skills only in a folder marked trusted in its settings, one answer
    per git top level. Starting a Freehand review marks the folder under review as trusted, and nothing else."""
    main = tmp / "trust-main"
    main.mkdir()
    fh_home = tmp / "trust-fh-home"
    fh_home.mkdir()
    settings = fh_home / "config.json"
    fake = tmp / "trust-freehand-cli"
    fake.write_text(FAKE_FREEHAND)
    fake.chmod(0o755)
    mode = tmp / "trust-fh-mode"
    mode.write_text("clean")
    fh = {**env, **GIT_ID, "MMR_FREEHAND_BIN": str(fake), "FAKE_FH_HOME": str(tmp / "trust-fh-sessions"),
          "FAKE_FH_MODE": str(mode), "MMR_CODEX_BIN": str(tmp / "no-codex"), "FREEHAND_HOME": str(fh_home)}

    def g(*args, cwd=main):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=cwd,
                           capture_output=True, text=True)
        return r.stdout.strip()

    def mmr(repo, *args, e=None):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env=e or fh, timeout=90)
        return r.returncode, r.stdout + r.stderr

    def projects():
        return json.loads(settings.read_text()).get("projects")

    def worktree(name):
        wt = tmp / f"trust-{name}"
        g("worktree", "add", "-q", str(wt), "-b", name)
        (wt / "a.txt").write_text(f"{name}\n")
        g("commit", "-qam", name, cwd=wt)
        return wt

    (main / "a.txt").write_text("one\n")
    (main / "AGENTS.md").write_text("Project rules.\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    settings.write_text(json.dumps({"model": "gpt-x", "notify": True}))
    mod = load_module()
    filed_file = tmp / "runs" / "freehand-trust.json"
    old_home, old_runs = os.environ.get("FREEHAND_HOME"), mod.RUNS_HOME
    os.environ["FREEHAND_HOME"], mod.RUNS_HOME = str(fh_home), tmp / "runs"
    try:
        main_key = mod.freehand_key(main)
        a = worktree("wt-a")
        a_key = mod.freehand_key(a)
        check(main_key != a_key and a_key == str(a.resolve()), "a worktree has its own trust key in Freehand")

        # A Freehand review marks its own folder as trusted, says so once, and keeps the other settings.
        check(mmr(a, "init", "--base", "main", "--intent-file", str(intent), "--spec",
                  "terra:max runner:freehand")[0] == 0, "a Freehand run starts in a worktree")
        code, out = mmr(a, "next", "--phase", "code")
        run_a = latest_run(a, fh)
        check(code == 0 and f"Freehand: Marked {a_key} as trusted in Freehand's settings" in out
              and "Tell the owner" not in out and projects() == {a_key: "trusted"}
              and json.loads(settings.read_text())["model"] == "gpt-x" and json.loads(settings.read_text())["notify"]
              and json.loads(filed_file.read_text()) == [a_key]
              and json.loads((run_a / "run.json").read_text())["freehand_trust"] == "trusted",
              "a Freehand round marks the folder under review as trusted, and only that folder")
        check(settings.read_text().endswith("\n") and '\n "model"' in settings.read_text(),
              "the settings file keeps Freehand's own layout")
        check(mod.freehand_trust(a) == ("trusted", a_key) and projects() == {a_key: "trusted"}
              and json.loads(filed_file.read_text()) == [a_key], "a second look changes nothing")

        # The main folder itself, reviewed without a worktree.
        check(mod.freehand_trust(main) == ("added", main_key) and projects()[main_key] == "trusted",
              "a review in the main folder marks the main folder")

        # A folder with nothing to load is left alone.
        plain = tmp / "trust-plain"
        plain.mkdir()
        (plain / "a.txt").write_text("x\n")
        g("init", "-q", "-b", "main", cwd=plain)
        before = settings.read_text()
        check(mod.freehand_trust(plain) == ("none", "") and settings.read_text() == before,
              "a folder with no AGENTS.md or project skills isn't marked")
        (plain / ".agents" / "skills" / "x").mkdir(parents=True)
        (plain / ".agents" / "skills" / "x" / "SKILL.md").write_text("---\nname: x\n---\n")
        check(mod.freehand_trust(plain)[0] == "added", "project skills count as something to load")

        # A no the owner gave in Freehand stays a no: for the folder, and for its main folder.
        settings.write_text(json.dumps({"projects": {a_key: "untrusted"}}))
        check(mod.freehand_trust(a) == ("untrusted", a_key) and projects() == {a_key: "untrusted"},
              "the owner's no for the folder stays")
        settings.write_text(json.dumps({"projects": {main_key: "untrusted", a_key: "trusted"}}))
        filed_file.write_text(json.dumps([a_key]))
        check(mod.freehand_trust(a) == ("untrusted", main_key) and projects() == {main_key: "untrusted"}
              and json.loads(filed_file.read_text()) == [],
              "the owner's no for the main folder covers its worktrees, and an answer filed here goes")
        settings.write_text(json.dumps({"projects": {main_key: "untrusted", a_key: "trusted"}}))
        check(mod.freehand_trust(a) == ("trusted", a_key) and projects()[a_key] == "trusted"
              and json.loads(filed_file.read_text()) == [], "the owner's own yes for a worktree stays")

        # An answer filed here is removed once its folder is gone. The owner's own answers are not.
        gone_key = str(tmp / "trust-owner-gone")
        settings.write_text(json.dumps({"projects": {gone_key: "trusted"}}))
        b = worktree("wt-b")
        b_key = mod.freehand_key(b)
        check(mod.freehand_trust(b) == ("added", b_key), "a second worktree is marked")
        g("worktree", "remove", "--force", str(b))
        c = worktree("wt-c")
        c_key = mod.freehand_key(c)
        mmr(c, "init", "--base", "main", "--intent-file", str(intent), "--spec", "terra:max runner:freehand")
        code, out = mmr(c, "next", "--phase", "code")
        check(code == 0 and f"Freehand: Marked {c_key} as trusted" in out
              and projects() == {gone_key: "trusted", c_key: "trusted"}
              and json.loads(filed_file.read_text()) == [c_key],
              "the answer of a removed worktree goes, and the owner's own answers stay")

        # A Codex run never touches Freehand's settings.
        d = worktree("wt-d")
        codex = {**env, **GIT_ID, "FREEHAND_HOME": str(fh_home)}
        mmr(d, "init", "--base", "main", "--intent-file", str(intent), "--spec", "terra:max", e=codex)
        code, out = mmr(d, "next", "--phase", "code", e=codex)
        check(code == 0 and "Freehand" not in out and mod.freehand_key(d) not in projects(),
              "a Codex run leaves Freehand's trust alone")

        # Settings that can't be read are never written over, and the round still opens.
        settings.write_text("{not json")
        check(mod.freehand_trust(d) == ("unreadable", mod.freehand_key(d)) and settings.read_text() == "{not json",
              "unreadable settings are left as they are")
        e = worktree("wt-e")
        mmr(e, "init", "--base", "main", "--intent-file", str(intent), "--spec", "terra:max runner:freehand")
        code, out = mmr(e, "next", "--phase", "code")
        check(code == 0 and "Round 1:" in out and "Freehand's settings couldn't be read or saved" in out
              and "Tell the owner in one line." in out and settings.read_text() == "{not json",
              "a round opens with unreadable settings, and the owner is told")
    finally:
        mod.RUNS_HOME = old_runs
        if old_home is None:
            os.environ.pop("FREEHAND_HOME", None)
        else:
            os.environ["FREEHAND_HOME"] = old_home


def legacy_findings_tests(tmp, env, intent):
    """A findings.tsv saved before the age column gains it at the next close; old rows read as undated."""
    repo = tmp / "legacy"
    repo.mkdir()

    def g(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=repo, capture_output=True)

    def mmr(*args):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **GIT_ID}, timeout=90)
        return r.returncode, r.stdout + r.stderr

    (repo / "a.txt").write_text("one\n")
    g("init", "-q", "-b", "main")
    g("add", "-A")
    g("commit", "-qm", "one")
    g("checkout", "-qb", "feature")
    (repo / "a.txt").write_text("two\n")
    g("commit", "-qam", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "legacy run starts")
    run = latest_run(repo, env)
    old_cols = ["id", "round", "phase", "reviewers", "sev", "loc", "status", "summary", "note"]
    (run / "findings.tsv").write_text("\t".join(old_cols) + "\n" + "R0-1\t0\tcode\tterra\tP1\ta.txt:1\trejected\tOld\tOld\n")
    state = json.loads((run / "run.json").read_text())
    for key in ("slices", "full_sweeps", "caps", "max_rounds"):
        state.pop(key, None)
    (run / "run.json").write_text(json.dumps(state))
    check(mmr("next", "--phase", "code")[0] == 0, "legacy run opens a round")
    Path(env["FAKE_MODE_FILE"]).write_text("finding")
    mmr("codex", "--reviewer", "terra")
    (run / "rounds" / "01" / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "1")
    (run / "rounds" / "01" / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tNew\ta.txt: Three\n")
    (repo / "a.txt").write_text("three\n")
    g("commit", "-qam", "WIP round 1")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "sweep" not in out, "legacy run closes without sweeps")
    rows = mmr_tsv(run / "findings.tsv")
    check(len(rows) == 2 and rows[0]["age"] == "" and rows[1]["age"] == "newer", "old rows stay, new rows are dated")
    check(mmr("report")[0] == 0 and mmr("status")[0] == 0, "legacy run still reports")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "full range" in out and "sweep" not in out, "legacy round 2 is full, with no sweep")


def mmr_tsv(path):
    lines = Path(path).read_text().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def picker_tests(tmp):
    """mmr picker: a small CDN loader only for a pushed, unchanged picker.js on GitHub; inline otherwise."""
    import base64
    import hashlib
    import shutil
    import re
    root = Path(MMR).parent.parent
    js = (root / "assets" / "picker.js").read_bytes()

    # The picker offers exactly the helper's reviewers, in its order, with its defaults.
    spec = importlib.util.spec_from_file_location("mmr", MMR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = re.findall(r"\['(\w+)','\w+','[\w.-]+','([gc])','(\w+)','([\w.]*)',([01]),([01])\]", js.decode())
    check([r[0] for r in rows] == mod.ALL_REVIEWERS, "picker lists every reviewer in the helper's order")
    check(all((r[1] == "g") == bool(r[3]) == (r[0] in mod.MODELS) for r in rows),
          "only Codex models get the OpenAI logo and fast mode")
    picked = " ".join(r[0] + ":" + r[2] + (":fast" if r[3] and r[5] == "1" else "") for r in rows if r[4] == "1")
    check(picked == mod.DEFAULT_SPEC, "picker starts with the default panel")
    text = js.decode()
    start = re.search(r"S=\{preset:'standard',code:(\d+),spare:(\d+)\}", text)
    check(start and (int(start[1]), int(start[2])) == (mod.CAPS["code"], mod.SPARE), "picker starts with Code 20, Spare 2")
    ranges = dict((m[0], (int(m[1]), int(m[2]))) for m in re.findall(r"\['(code|spare)','\w+','[^']+',(\d+),(\d+),", text))
    check(ranges == {"code": mod.CODE_RANGE, "spare": mod.SPARE_RANGE}, "picker steppers use the helper's ranges")
    ids = dict(re.findall(r"\['(\w+)','\w+','([\w.-]+)','[gc]'", text))
    check(ids == {**mod.MODELS, **{k: v for k, v in mod.CLAUDE_IDS.items() if k != "claude"}},
          "picker and helper name the same model for each reviewer")
    logos = re.findall(r"lg\('([^']+)'\)", text)
    check(len(logos) == 2 and logos == re.findall(r"lg\('([^']+)'\)", (root / "assets" / "summary.js").read_text()),
          "the summary uses the picker's two logos")
    presets = [int(c) for c in re.findall(r"\['(?:standard|long|max)','\w+',(\d+)\]", text)]
    check(len(presets) == 3 and all(mod.CODE_RANGE[0] <= c <= mod.CODE_RANGE[1] for c in presets),
          "picker presets are valid Code caps")

    def skill_at(folder):
        (folder / "scripts").mkdir(parents=True)
        (folder / "assets").mkdir()
        shutil.copy(MMR, folder / "scripts" / "mmr.py")
        (folder / "assets" / "picker.js").write_bytes(js)

    def g(cwd, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t", *args], cwd=cwd,
                              capture_output=True, text=True).stdout.strip()

    def picker(folder, *args):
        r = subprocess.run([sys.executable, str(folder / "scripts" / "mmr.py"), "picker", *args],
                           capture_output=True, text=True, timeout=60, env={**os.environ, "MMR_FREEHAND_BIN": ""})
        return r.returncode, r.stdout

    skill = tmp / "picker-skill"
    skill_at(skill)
    code, out = picker(skill)
    check(code == 0 and "Picker: Inline" in out and js.decode() in out, "picker outside git is sent inline")
    g(skill, "init", "-q", "-b", "main")
    g(skill, "add", "-A")
    g(skill, "commit", "-qm", "one")
    check("Inline, because the latest picker.js commit isn't pushed" in picker(skill)[1], "unpushed picker is sent inline")
    g(skill, "remote", "add", "origin", "https://github.com/o/r.git")
    g(skill, "update-ref", "refs/remotes/origin/main", "HEAD")
    sha = g(skill, "rev-parse", "HEAD")
    sri = "sha384-" + base64.b64encode(hashlib.sha384(js).digest()).decode()
    code, out = picker(skill)
    widget = out.split("Widget code:\n", 1)[-1]
    check(code == 0 and f"cdn.jsdelivr.net/gh/o/r@{sha}/assets/picker.js'" in out and sri in out,
          "pushed picker loads from the CDN at its commit, checksum pinned")
    check(widget.startswith('<h2 class="sr-only">') and len(widget) < 1500 and "offline picker" in widget,
          "the loader is small and offers the offline picker")
    check("Inline, because --offline" in picker(skill, "--offline")[1], "--offline sends it inline")
    (skill / "assets" / "picker.js").write_bytes(js + b"\n")
    check("Inline, because picker.js has uncommitted changes" in picker(skill)[1], "a changed picker is sent inline")
    (skill / "assets" / "picker.js").write_bytes(js)
    g(skill, "remote", "set-url", "origin", "https://gitlab.com/o/r.git")
    check("Inline, because origin isn't a GitHub repo" in picker(skill)[1], "a non-GitHub origin is sent inline")
    mono = tmp / "picker-mono"
    skill_at(mono / "skills" / "mmr")
    g(mono, "init", "-q", "-b", "main")
    g(mono, "add", "-A")
    g(mono, "commit", "-qm", "one")
    g(mono, "remote", "add", "origin", "git@github.com:o/mono.git")
    g(mono, "update-ref", "refs/remotes/origin/main", "HEAD")
    check(f"gh/o/mono@{g(mono, 'rev-parse', 'HEAD')}/skills/mmr/assets/picker.js'" in picker(mono / "skills" / "mmr")[1],
          "a skill in a repo subfolder gets the right CDN path")
    installed = Path.home() / ".claude" / "agents" / "multimodel-reviewer.md"
    check(not installed.exists() or installed.read_text() == (root / "agents" / "multimodel-reviewer.md").read_text(),
          "the installed reviewer agent matches the repo copy")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="mmr-test-"))
    repo = tmp / "repo"
    repo.mkdir()
    fake = tmp / "codex"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    modes = tmp / "modes"
    modes.write_text("")
    env = {**os.environ, "MMR_CODEX_BIN": str(fake), "FAKE_MODE_FILE": str(modes),
           "MMR_TICK_SECONDS": "1", "MMR_QUIET_SECONDS": "2", "MMR_RUNS_HOME": str(tmp / "runs"),
           # No test reaches the Freehand CLI of this machine: The runner tests name a fake one.
           "MMR_FREEHAND_BIN": str(tmp / "no-freehand"), "FREEHAND_HOME": str(tmp / "no-freehand-home")}

    def sh(*cmd):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True)

    def commit(text, msg):
        (repo / "a.txt").write_text(text)
        sh("git", "add", "-A")
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t.t", "commit", "-qm", msg)

    def mmr(*args, extra=None):
        r = subprocess.run([sys.executable, MMR, "--repo", str(repo), *args], capture_output=True,
                           text=True, env={**env, **(extra or {})}, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def run_dir():
        return latest_run(repo, env)

    def rd(n):
        return run_dir() / "rounds" / f"{n:02d}"

    def reviewers(n, terra="clean", claude="NO BLOCKING ISSUES."):
        modes.write_text(terra)
        check(mmr("codex", "--reviewer", "terra")[0] == (0 if terra != "bad" else 1), f"terra round {n}")
        # Older runs call their Opus reviewer "claude".
        who = "claude" if "claude" in json.loads((run_dir() / "run.json").read_text()).get(
            "reviewers", ["claude"]) else "opus"
        (rd(n) / f"{who}.answer.md").write_text(claude)
        check(mmr("claude-result", "--seconds", "60")[0] == 0, f"{who} round {n}")

    intent = tmp / "intent.md"
    intent.write_text("Make a.txt say two.\n")
    parser_tests()
    slice_unit_tests()
    start_gate_tests(tmp, env, intent)
    location_tests(tmp, env, intent)
    slice_tests(tmp, env, intent)
    sweep_tests(tmp, env, intent)
    status_tests(tmp, env, intent)
    wake_and_docs_tests(tmp, env, intent)
    review_fix_tests(tmp, env, intent)
    fix_chain_tests(tmp, env, intent)
    constraints_tests(tmp, env, intent)
    freehand_tests(tmp, env, intent)
    freehand_trust_tests(tmp, env, intent)
    legacy_findings_tests(tmp, env, intent)

    sh("git", "init", "-q", "-b", "main")
    commit("one\n", "one")
    sh("git", "checkout", "-qb", "feature")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))
    check(code == 1 and "Nothing to review" in out, "refuses empty diff")
    commit("two\n", "two")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main")[0] == 1, "refuses missing intent")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "init")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 1, "refuses second run")
    # Every reviewer sweeps in this run, as in runs saved before codex_sweeps_from, so round 2 can merge two.
    state = json.loads((run_dir() / "run.json").read_text())
    state.pop("codex_sweeps_from")
    (run_dir() / "run.json").write_text(json.dumps(state))
    check(subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True,
                         text=True).stdout == "", "run folder leaves the tree clean")

    # Round 1: full diff, one finding, a malformed Codex rerun, a rejection.
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "full" in out, "round 1 full")
    prompt = (rd(1) / "prompt.md").read_text()
    check("Make a.txt say two." in prompt and "## Reviewer rules" in prompt, "prompt has intent and rules")
    check("+two" in (rd(1) / "diff.patch").read_text(), "diff written")
    check(mmr("next", "--phase", "code")[0] == 1, "refuses second open round")
    check(mmr("barrier")[0] == 1, "barrier blocks before results")
    reviewers(1, terra="bad")
    flags = Path(str(modes) + ".args").read_text()
    check('web_search="live"' in flags and "-s read-only" in flags, "web on, sandbox read-only")
    check("--disable apps" in flags and "--disable plugins" in flags and "--disable multi_agent" in flags,
          "apps, plugins and subagents off")
    check("danger" not in flags and "workspace-write" not in flags, "no write access flags")
    check("service_tier" not in flags, "fast mode is off by default")
    check("web search" in (rd(1) / "prompt.md").read_text(), "prompt has the web rule")
    check('cite the code that lets it happen, as file:line' in prompt and '"reachability unverified"' in prompt,
          "prompt asks for the entry point of a scenario finding")
    check("## Project constraints" not in prompt, "no constraints section without a constraints doc")
    check(mmr("barrier")[0] == 1, "barrier blocks on malformed")
    modes.write_text("finding")
    check(mmr("codex", "--reviewer", "terra")[0] == 0, "rerun passes")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 1 and "already has" in out, "refuses rerun after success")
    check(mmr("barrier")[0] == 0, "barrier passes")
    code, out = mmr("close")
    check(code == 1 and "triage.tsv" in out, "findings need triage")
    (rd(1) / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tBad value\ta.txt: Use three\n")
    code, out = mmr("close")
    check(code == 1 and "WIP commit" in out, "accepted needs a commit")
    commit("three\n", "WIP multimodel-review round 1")
    code, out = mmr("close")
    check(code == 1 and "--tests" in out, "accepted needs tests")
    check(mmr("close", "--tests", "make test")[0] == 0, "close round 1")

    # Round 2: full, Terra and Claude raise the same finding, merged into one accepted row.
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "full" in out, "round 2 full")
    check("R1-1 a.txt:1: a.txt: Use three" in (rd(2) / "prompt.md").read_text(), "fix list in prompt")
    reviewers(2, terra="finding", claude="[P1] a.txt:1 | x -> y | Do z.")
    (rd(2) / "triage.tsv").write_text(
        HEADER + "terra,opus\tP1\ta.txt:1\taccepted\tStill wrong\ta.txt: Use four\n")
    commit("four\n", "WIP multimodel-review round 2")
    check(mmr("close", "--tests", "make test")[0] == 0, "close round 2")

    # Round 3: delta, clean by rejection, so Code converges.
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "delta" in out, "round 3 delta")
    delta = (rd(3) / "diff.patch").read_text()
    check("+four" in delta and "-three" in delta and "-one" not in delta, "delta covers only the last fix")
    reviewers(3, terra="finding")
    (rd(3) / "triage.tsv").write_text(
        HEADER + "terra\tP1\ta.txt:1\trejected\tNot real\tCaller guards it: a.txt:1\n")
    code, out = mmr("close")
    check(code == 0 and "Code converged" in out, "code converges on rejection")

    # Gates: Docs needs cleanup.md; Final needs Docs.
    code, out = mmr("next", "--phase", "docs")
    check(code == 1 and "cleanup.md" in out, "docs needs cleanup")
    check(mmr("next", "--phase", "final")[0] == 1, "final needs docs")
    (run_dir() / "cleanup.md").write_text("Deleted nothing. Tests: make test passed.\n")
    check(mmr("next", "--phase", "docs")[0] == 0, "docs round")
    ledger = (rd(4) / "prompt.md").read_text()
    check("Caller guards it" in ledger, "ledger in prompt")
    reviewers(4)
    check(mmr("close")[0] == 0, "docs clean")

    # Evidence round reopens Code on an accepted P1.
    commit("five\n", "WIP evidence fix")
    check(mmr("next", "--phase", "evidence", "--note", "Device run showed five")[0] == 0, "evidence round")
    reviewers(5, terra="finding")
    (rd(5) / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tDevice bug\ta.txt: Use six\n")
    commit("six\n", "WIP round 5")
    code, out = mmr("close", "--tests", "make test")
    check(code == 0 and "reopened" in out, "evidence reopens code")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "delta" in out, "reopened code is delta")
    reviewers(6)
    check(mmr("close")[0] == 0, "reopened code converges")

    # Final in a run saved before Final became a check: a full round 1, then a delta round that still fails.
    state = json.loads((run_dir() / "run.json").read_text())
    state.pop("final_check")
    (run_dir() / "run.json").write_text(json.dumps(state))
    code, out = mmr("next", "--phase", "final")
    check(code == 0 and "full range" in out, "an older run's Final round 1 is full")
    reviewers(7, terra="finding")
    (rd(7) / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tLast bug\ta.txt: Use seven\n")
    commit("seven\n", "WIP round 7")
    check(mmr("close", "--tests", "make test")[0] == 0, "final fix")
    check(mmr("next", "--phase", "final")[0] == 0, "final delta")
    reviewers(8, terra="finding")
    (rd(8) / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\taccepted\tStill bad\tNope\n")
    code, out = mmr("close", "--tests", "make test")
    check(code == 1 and "unreviewed" in out, "last round refuses a fix")
    (rd(8) / "triage.tsv").write_text(HEADER + "terra\tP1\ta.txt:1\topen\tStill bad\tNeeds a redesign\n")
    code, out = mmr("close")
    check(code == 0 and "STOP" in out, "final failure stops")
    code, out = mmr("next", "--phase", "final")
    check(code == 3, "stopped run refuses rounds")

    # Report and archive.
    code, out = mmr("report")
    check(code == 0 and "| terra |" in out and "| sol |" not in out and "Still bad" in out, "report")
    check("Caller guards it" not in out.split("## Disputed")[1].split("## Tests")[0], "single rejection not disputed")
    check("make test" in out and "git reset --soft" in out, "report has tests and squash")
    check("No full sweep came back clean: The last one (round 2) accepted 1 finding(s)" in out,
          "the report says when no full sweep was clean")

    # The reviewer summary every review ends with: the report's numbers as widget code, the winner first.
    report = out
    code, out = mmr("summary", "--offline")
    data = json.loads(re.search(r"window\.MMR_SUMMARY=(.*?);</script>", out)[1])
    by = {r["id"]: r for r in data["rows"]}
    leader = re.search(r"Leader by rule \(.*\): (\w+)", report)[1]
    widget = out.split("Widget code:\n", 1)[-1]
    check(code == 0 and "Summary: Inline, because --offline" in out and f"Winner: {leader} (by rule)" in out
          and widget.startswith('<h2 class="sr-only">Review summary by reviewer')
          and (Path(MMR).parent.parent / "assets" / "summary.js").read_text() in widget,
          "summary prints the widget code and the winner by rule")
    check(data["rows"][0]["id"] == leader and [r["winner"] for r in data["rows"]] == [True, False],
          "the summary lists the winner first")
    for who in ("terra", "opus"):
        cells = [c.strip() for c in re.search(rf"\| {who} \|.*", report)[0].split("|")]
        check([str(by[who][k]) for k in ("raised", "accepted", "rejected")] == cells[2:5]
              and by[who]["alone"] <= by[who]["accepted"], f"the summary's numbers for {who} match the report")
    check((by["terra"]["kind"], by["terra"]["model"]) == ("g", "gpt-6.1-terra")
          and (by["opus"]["kind"], by["opus"]["model"]) == ("c", "claude-opus-5-5"),
          "each reviewer has its logo kind and model")
    other = "opus" if leader == "terra" else "terra"
    code, out = mmr("summary", "--offline", "--winner", other)
    data = json.loads(re.search(r"window\.MMR_SUMMARY=(.*?);</script>", out)[1])
    check(code == 0 and data["rows"][0]["id"] == other and data["rows"][0]["winner"]
          and f"Winner: {other} (chosen with --winner)" in out, "--winner marks the fixer's own choice")
    code, out = mmr("summary", "--winner", "sol")
    check(code == 1 and "--winner takes one of this run's reviewers" in out, "--winner refuses another reviewer")
    check("Summary: " in mmr("summary")[1], "summary runs without --offline")
    code, out = mmr("archive")
    check(code == 0 and "Archived" in out, "archive")
    state = json.loads((run_dir() / "run.json").read_text())
    check(state["finished"] is True, "run finished")

    # Second run: caps, crash, time cap, rerun limit, monitor.
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent))[0] == 0, "new run after finish")
    code, out = mmr("summary", "--offline")
    data = json.loads(re.search(r"window\.MMR_SUMMARY=(.*?);</script>", out)[1])
    check(code == 0 and "Winner: None, because no finding was accepted" in out and data["winner"] is None
          and [(r["raised"], r["winner"], r["minutes"]) for r in data["rows"]] == [(0, False, "-")] * 2,
          "a run with nothing accepted has no winner")
    state = json.loads((run_dir() / "run.json").read_text())
    state.pop("reviewers")  # Sol's panel, for the two-Codex scenarios below.
    check(state["caps"]["code"] == 20 and state["max_rounds"] == 26, "new runs store Code 20 and limit 26")
    state["phase_rounds"]["code"] = 20
    (run_dir() / "run.json").write_text(json.dumps(state))
    code, out = mmr("next", "--phase", "code")
    check(code == 3 and "20 rounds" in out, "code cap")
    state["phase_rounds"]["code"] = 0
    state["rounds"] = 26
    (run_dir() / "run.json").write_text(json.dumps(state))
    check(mmr("next", "--phase", "code")[0] == 3, "hard stop")
    old = {k: v for k, v in state.items() if k not in ("caps", "max_rounds")}
    old["rounds"], old["phase_rounds"]["code"] = 0, 12
    (run_dir() / "run.json").write_text(json.dumps(old))
    code, out = mmr("next", "--phase", "code")
    check(code == 3 and "12 rounds" in out, "a run saved before keeps Code 12")
    old["phase_rounds"]["code"], old["rounds"] = 0, 18
    (run_dir() / "run.json").write_text(json.dumps(old))
    code, out = mmr("next", "--phase", "code")
    check(code == 3 and "18 rounds" in out, "a run saved before keeps the 18 limit")
    state["rounds"] = 0
    (run_dir() / "run.json").write_text(json.dumps(state))
    check(mmr("next", "--phase", "code")[0] == 0, "round after caps")

    modes.write_text("crash crash")
    check(mmr("codex", "--reviewer", "sol")[0] == 1, "crash attempt 1")
    check(mmr("codex", "--reviewer", "sol")[0] == 1, "crash attempt 2")
    code, out = mmr("codex", "--reviewer", "sol")
    check(code == 4 and "limit" in out, "rerun limit")

    modes.write_text("hang")
    code, out = mmr("codex", "--reviewer", "terra", extra={"MMR_CAP_SECONDS": "6"})
    check(code == 1 and "terra attempt 1: timeout" in out, "the runner stops a pass at the time cap and says so")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 4 and "hung" in out, "no rerun after timeout")
    check(len((rd(1) / "terra.a1.monitor.log").read_text().splitlines()) >= 3, "the runner logged its readings")

    # A silent reviewer is stopped at the silence limit, well before the total cap.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "third run")
    check(mmr("next", "--phase", "code")[0] == 0, "third run round")
    code, out = mmr("codex", "--reviewer", "sol")
    check(code == 1 and "isn't a reviewer" in out, "new runs refuse Sol")
    check("sol" not in mmr("barrier")[1], "barrier doesn't wait for Sol")
    modes.write_text("hang")
    began = time.time()
    code, out = mmr("codex", "--reviewer", "terra", extra={"MMR_SILENCE_SECONDS": "3"})
    check(code == 1 and "stalled" in out and time.time() - began < 15, "silence limit stops it")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 4 and "hung" in out, "no rerun after a stall")

    # A Codex usage limit isn't a crash: It doesn't use up the rerun, and a pass stops after three of them.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "limit run")
    check(mmr("next", "--phase", "code")[0] == 0, "limit run round")
    modes.write_text("limit crash limit")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 1 and "terra attempt 1: limit" in out and "try again at Dec 2nd, 2026 11:42 AM" in out,
          "a usage limit shows Codex's reset time")
    check("terra: limit" in mmr("barrier")[1] and "terra: limit" in mmr("status")[1], "barrier and status name it")
    check("attempt 2: crash" in mmr("codex", "--reviewer", "terra")[1], "a crash after a limit is attempt 2")
    check("attempt 3: limit" in mmr("codex", "--reviewer", "terra")[1], "a second limit is attempt 3")
    modes.write_text("clean")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and "attempt 4: ok" in out, "two limits and one crash still leave the one rerun")
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "limit loop run")
    check(mmr("next", "--phase", "code")[0] == 0, "limit loop round")
    modes.write_text("limit limit limit")
    for attempt in (1, 2, 3):
        check(f"attempt {attempt}: limit" in mmr("codex", "--reviewer", "terra")[1], f"limit {attempt}")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 4 and "hit its usage limit 3 times" in out and "Tell the owner when the limit resets" in out,
          "a pass isn't rerun after three usage limits")

    # A model that glitches into noise is retried twice by the helper itself, on the same tier.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
              "--fast", "terra")[0] == 0, "noise run")
    check(mmr("next", "--phase", "code")[0] == 0, "noise run round")
    modes.write_text("noise noise clean")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and "terra attempt 1: garbled" in out and "Unreadable answer" in out
          and "Garbled answer 1 of 3, so it runs again on the same tier" in out and "terra attempt 2: garbled" in out
          and "terra attempt 3: ok" in out, "a garbled answer is retried twice, and the third try can succeed")
    check('service_tier="priority"' in Path(str(modes) + ".args").read_text(), "the retries keep the fast tier")
    check(mmr("barrier")[1].count("terra: ok") == 1, "the barrier sees the good answer")
    code, out = mmr("drop", "--reviewer", "terra", "--reason", "No reason")
    check(code == 0 and "terra is out of the review, from the end of this round" in out,
          "a reviewer can be dropped even after it answered")

    # Three garbled answers in a row: The round stops there until the owner decides.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "drop run")
    check(mmr("next", "--phase", "code")[0] == 0, "drop run round")
    modes.write_text("noise noise noise noise clean")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 1 and "terra attempt 3: garbled" in out and "attempt 4" not in out,
          "after three garbled answers the helper stops retrying")
    code, out = mmr("barrier")
    check(code == 1 and "terra: garbled" in out and "Ask the owner whether to go on without that reviewer" in out,
          "the barrier blocks and says to ask the owner")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 1 and "answered with noise 3 times in a row" in out and "mmr.py replace" in out,
          "nothing reruns it again until the owner has said so")
    code, out = mmr("codex", "--reviewer", "terra", "--after-garbled")
    check(code == 1 and "terra attempt 4: garbled" in out and "attempt 5" not in out,
          "the owner's extra try is one attempt, with no automatic retries after it")
    (rd(1) / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    check(mmr("claude-result", "--seconds", "60")[0] == 0 and mmr("barrier")[0] == 1, "the barrier still blocks")
    code, out = mmr("drop", "--reviewer", "terra", "--reason", "Garbled four times")
    check(code == 0 and "terra: skipped for round 1." in out and "terra is out of the review" in out
          and "Leaving when this round closes: terra" in mmr("status")[1], "the owner goes on without terra")
    code, out = mmr("drop", "--reviewer", "opus", "--reason", "Opus too")
    check(code == 1 and "A review needs at least one reviewer" in out, "the last reviewer can't be dropped")
    check(mmr("codex", "--reviewer", "terra")[0] == 1, "a dropped reviewer isn't run again")
    code, out = mmr("barrier")
    check(code == 0 and "terra: skipped" in out and "Barrier passed" in out, "the barrier passes on the other answer")
    check("Code converged" in mmr("close")[1], "the round closes on opus's answer alone")
    state = json.loads((run_dir() / "run.json").read_text())
    check(state["reviewers"] == ["opus"] and state["former"] == ["terra"] and "leaving" not in state,
          "terra has left the panel once the round is closed")
    report = mmr("report")[1]
    check("## Reviewers that left the review" in report and "- Round 1: terra left. Garbled four times" in report
          and "| terra |" in report and "| opus |" in report, "the report says who left, and keeps their numbers")
    code, out = mmr("summary", "--offline")
    data = json.loads(re.search(r"window\.MMR_SUMMARY=(.*?);</script>", out)[1])
    check(code == 0 and {r["id"] for r in data["rows"]} == {"terra", "opus"}, "the summary keeps a reviewer that left")

    # The owner replaces the reviewer: Another model takes its unanswered pass now, and its place from then on.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "replace run")
    check(mmr("next", "--phase", "code")[0] == 0, "replace run round")
    modes.write_text("noise noise noise finding")
    mmr("codex", "--reviewer", "terra")
    for bad, why in (("opus", "is or was already a reviewer"), ("sol luna", "--with takes one reviewer"),
                     ("venus", "Unknown reviewer")):
        code, out = mmr("replace", "--reviewer", "terra", "--with", bad, "--reason", "Garbled")
        check(code == 1 and why in out, f"replace refuses: {bad}")
    code, out = mmr("replace", "--reviewer", "terra", "--with", "sol:high", "--reason", "Garbled")
    check(code == 0 and "sol takes terra's place" in out and "Start it now: `mmr.py gpt --reviewer sol`" in out
          and "sol (high, standard)" in out, "replace puts another model in and says how to start it")
    code, out = mmr("codex", "--reviewer", "sol")
    check(code == 0 and "sol attempt 1: ok; 1 finding" in out, "the new reviewer takes the unanswered pass")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.2-sol" in flags and 'model_reasoning_effort="high"' in flags, "at its own model and effort")
    (rd(1) / "opus.answer.md").write_text("NO BLOCKING ISSUES.")
    mmr("claude-result", "--seconds", "60")
    check(mmr("barrier")[0] == 0, "the barrier passes with the new reviewer's answer")
    (rd(1) / "triage.tsv").write_text(HEADER + "sol\tP1\ta.txt:1\trejected\tNot real\tGuarded: a.txt:1\n")
    check(mmr("close")[0] == 0, "the round closes with the new reviewer's finding")
    state = json.loads((run_dir() / "run.json").read_text())
    check(state["reviewers"] == ["sol", "opus"] and state["former"] == ["terra"], "sol has terra's place in the panel")
    check("- Round 1: terra left, replaced by sol. Garbled" in mmr("report")[1], "the report names the replacement")
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "claude replace run")
    check(mmr("next", "--phase", "code")[0] == 0, "claude replace round")
    modes.write_text("noise noise noise")
    mmr("codex", "--reviewer", "terra")
    code, out = mmr("replace", "--reviewer", "terra", "--with", "fable", "--reason", "Garbled")
    check(code == 0 and "Claude Agent fable: model fable, effort xhigh" in out and "fable.answer.md" in out,
          "a Claude model can take a Codex reviewer's place, and replace prints its Agent line")

    # A Claude reviewer's garbled answer: The helper says to spawn a fresh Agent, twice at most.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "claude noise run")
    check(mmr("next", "--phase", "code")[0] == 0, "claude noise round")
    noise = "posite alip Sousa PROPERTY syd Poz scheme HOTEL " * 12 + "_attach " * 300
    (rd(1) / "opus.answer.md").write_text(noise)
    code, out = mmr("claude-result", "--seconds", "60")
    check(code == 1 and "opus attempt 1: garbled" in out and "Garbled answer 1 of 3: Spawn a fresh Agent" in out,
          "a Claude reviewer's garbled answer asks for a fresh Agent")
    mmr("claude-result", "--seconds", "60")
    code, out = mmr("claude-result", "--seconds", "60")
    check(code == 1 and "opus attempt 3: garbled" in out and "Spawn a fresh Agent" not in out,
          "after three garbled answers it asks for no more Agents")
    code, out = mmr("claude-result", "--seconds", "60")
    check(code == 1 and "answered with noise 3 times in a row" in out, "and takes no fourth answer on its own")

    # An answer in any clear form is taken, and the prompt asks for none.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "fourth run")
    check(mmr("next", "--phase", "code")[0] == 0, "fourth run round")
    check("Any clear form is fine" in (rd(1) / "prompt.md").read_text(), "prompt doesn't demand a format")

    # A Codex exit error after a full answer keeps the paid-for answer.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "fifth run")
    check(mmr("next", "--phase", "code")[0] == 0, "fifth run round")
    modes.write_text("late-crash")
    code, out = mmr("codex", "--reviewer", "terra")
    check(code == 0 and "attempt 1: ok; 1 finding" in out, "answer survives a late exit error")

    # A run from before Sol was dropped finishes with its three reviewers.
    mmr("stop", "--reason", "Next scenario.")
    check(mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")[0] == 0, "sixth run")
    state = json.loads((run_dir() / "run.json").read_text())
    state.pop("reviewers")
    (run_dir() / "run.json").write_text(json.dumps(state))
    check(mmr("next", "--phase", "code")[0] == 0, "sixth run round")
    modes.write_text("finding")
    check(mmr("codex", "--reviewer", "sol")[0] == 0, "older run still runs Sol")
    reviewers(1)
    code, out = mmr("barrier")
    check(code == 0 and "sol: ok" in out, "older run's barrier includes Sol")
    code, out = mmr("close")
    check(code == 1 and "triage.tsv" in out, "older run needs Sol's finding triaged")
    (rd(1) / "triage.tsv").write_text(HEADER + "sol\tP1\ta.txt:1\trejected\tNot real\tGuarded: a.txt:1\n")
    check(mmr("close")[0] == 0, "older run closes with Sol's finding")
    check("| sol |" in mmr("report")[1], "older run's report keeps Sol")

    # Picker options: reviewers, fast mode and round limit are saved with the run.
    mmr("stop", "--reason", "Next scenario.")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", "--reviewers", "bogus")
    check(code == 1 and "--reviewers" in out, "unknown reviewer refused")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", "--max-rounds", "0")
    check(code == 1 and "--max-rounds" in out, "bad round limit refused")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "astra,terra", "--fast", "off", "--max-rounds", "2")
    check(code == 0 and "Reviewers astra (xhigh, standard), terra (max, standard); round limit 2" in out,
          "options saved")
    check(mmr("next", "--phase", "code")[0] == 0, "options run round 1")
    modes.write_text("clean")
    check(mmr("codex", "--reviewer", "astra")[0] == 0, "Astra runs")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.2-astra" in flags and "service_tier" not in flags, "Astra model, no fast tier")
    check(mmr("codex", "--reviewer", "terra")[0] == 0, "Terra runs")
    code, out = mmr("barrier")
    check(code == 0 and "claude" not in out, "barrier needs only the chosen reviewers")
    check(mmr("codex", "--reviewer", "sol")[1].count("isn't a reviewer") == 1, "unchosen Codex refused")
    check(mmr("close")[0] == 0, "options run closes round 1")
    commit("nine\n", "WIP evidence")
    check(mmr("next", "--phase", "evidence", "--note", "Device run")[0] == 0, "round 2 of 2")
    modes.write_text("clean clean")
    mmr("codex", "--reviewer", "astra")
    mmr("codex", "--reviewer", "terra")
    check(mmr("close")[0] == 0, "round 2 closes")
    commit("ten\n", "WIP evidence 2")
    code, out = mmr("next", "--phase", "evidence", "--note", "Again")
    check(code == 3 and "2 rounds" in out, "round limit stops the run")
    code, out = mmr("status")
    check("of 2" in out and "terra (max, standard)" in out, "status shows the options")
    check("round limit 2" in mmr("report")[1], "report shows the options")

    # Fast mode per Codex reviewer.
    mmr("stop", "--reason", "Next scenario.")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "terra,claude", "--fast", "claude")
    check(code == 1 and "--fast" in out, "fast mode refused for Claude")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "terra,claude", "--fast", "sol")
    check(code == 1 and "--fast" in out, "fast mode refused for an unchosen reviewer")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "terra,claude,astra", "--fast", "astra", "--max-rounds", "6")
    check(code == 0 and "Reviewers terra (max, standard), opus (xhigh), astra (xhigh, fast); round limit 6" in out,
          "per-model fast mode saved")
    check(mmr("next", "--phase", "code")[0] == 0, "per-model run round 1")
    modes.write_text("clean clean")
    mmr("codex", "--reviewer", "astra")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.2-astra" in flags and 'service_tier="priority"' in flags, "Astra runs fast")
    mmr("codex", "--reviewer", "terra")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.1-terra" in flags and "service_tier" not in flags, "Terra runs standard")
    mmr("stop", "--reason", "Next scenario.")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "terra,claude,sol", "--fast", "on")
    check(code == 0 and "terra (max, fast), opus (xhigh), sol (max, fast)" in out,
          "fast on covers every Codex reviewer")
    check(mmr("next", "--phase", "code")[0] == 0, "fast-on run round 1")
    modes.write_text("clean clean")
    mmr("codex", "--reviewer", "sol")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.2-sol" in flags and 'service_tier="priority"' in flags, "Sol runs fast")
    mmr("codex", "--reviewer", "terra", "--standard-tier")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6.1-terra" in flags and "service_tier" not in flags, "--standard-tier still overrides")

    # Effort per reviewer, and Luna.
    mmr("stop", "--reason", "Next scenario.")
    for bad in ("terra=ultra", "claude=bogus", "astra=max", "terra"):
        code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                        "--reviewers", "terra,claude,luna", "--effort", bad)
        check(code == 1 and "--effort" in out, f"bad effort refused: {bad}")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--reviewers", "terra,claude,luna", "--effort", "terra=high, claude=xhigh",
                    "--fast", "luna")
    check(code == 0 and "terra (high, standard), opus (xhigh), luna (max, fast)" in out, "efforts saved")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "Claude Agent opus: model opus, effort xhigh, answer file " in out
          and "opus.answer.md" in out and "luna (max, fast)" in out,
          "next prints the settings and the Claude Agent's model and effort")
    modes.write_text("clean clean")
    mmr("codex", "--reviewer", "terra")
    flags = Path(str(modes) + ".args").read_text()
    check('model_reasoning_effort="high"' in flags and "service_tier" not in flags, "Terra runs at high")
    mmr("codex", "--reviewer", "luna")
    flags = Path(str(modes) + ".args").read_text()
    check("-m gpt-6-luna" in flags and 'model_reasoning_effort="max"' in flags
          and 'service_tier="priority"' in flags, "Luna runs at max, fast")
    meta = json.loads((rd(1) / "terra.a1.meta.json").read_text())
    check(meta["effort"] == "high", "meta records the run's effort")

    # Typed options: name[:effort][:fast], fast only when asked, rounds optional.
    cases = {
        "terra:max:fast opus:xhigh code:20 spare:2": "Reviewers terra (max, fast), opus (xhigh); round limit 26 "
                                                     "(Code 20, Docs 2, Final 2, Spare 2)",
        "terra:fast opus": "Reviewers terra (max, fast), opus (xhigh); round limit 26",
        "terra:high astra:max": "Reviewers terra (high, standard), astra (max, standard); round limit 26",
        "": "Reviewers terra (max, standard), astra (xhigh, standard); round limit 26",
        "code:35": "Reviewers terra (max, standard), astra (xhigh, standard); round limit 41 "
                   "(Code 35, Docs 2, Final 2, Spare 2)",
        "astra terra": "Reviewers astra (xhigh, standard), terra (max, standard); round limit 26",
        "astra:max:fast": "Reviewers astra (max, fast); round limit 26",
        "terra code:50 spare:6": "round limit 60 (Code 50, Docs 2, Final 2, Spare 6)",
        "Terra:MAX:Fast, Opus": "Reviewers terra (max, fast), opus (xhigh); round limit 26",
        "terra:max opus:xhigh luna:low:fast spare:6.": "luna (low, fast); round limit 30",
        "luna:fast:medium claude:low": "Reviewers luna (medium, fast), opus (low); round limit 26",
        "terra fable:high sonnet haiku:low": "Reviewers terra (max, standard), fable (high), sonnet (xhigh), "
                                             "haiku (low); round limit 26",
    }
    for spec, want in cases.items():
        code, out = mmr("options", spec)
        check(code == 0 and want in out, f"options parse: {spec!r}")
    for spec in ("terra:maxx", "opus:fast", "fable:fast", "opus claude", "terra terra", "rounds:12", "code:19", "code:51", "code", "spare:1", "spare:7", "venus",
                 "terra:max:high", "terra:fast:fast", "terra:", "pick terra"):
        code, out = mmr("options", spec)
        check(code == 1 and "Init:" not in out, f"options refused: {spec!r}")
    code, out = mmr("options", "terra:fast opus")
    check('Init: --spec "terra:max:fast opus:xhigh code:20 spare:2 runner:codex"' in out, "options print the init spec")
    code, out = mmr("options", "rounds:12")
    check(code == 1 and "code:<20-50>" in out, "rounds: points to code: and spare:")
    mmr("stop", "--reason", "Next scenario.")
    plain = [sys.executable, MMR, "--repo", str(repo), "init", "--base", "main", "--intent-file", str(intent), "--new"]
    for extra, want, label in (
            ([], "Reviewers terra (max, standard), astra (xhigh, standard); round limit 26",
             "init with no options starts the default panel, at standard speed"),
            (["--spec", ""], "Reviewers terra (max, standard), astra (xhigh, standard); round limit 26",
             "an empty --spec starts the default panel"),
            (["--fast", "terra"], "Reviewers terra (max, fast), astra (xhigh, standard)",
             "--fast turns fast mode on for the default panel's reviewers"),
            (["--reviewers", "astra,terra"], "Reviewers astra (xhigh, standard), terra (max, standard)",
             "--reviewers alone runs at standard speed, with each model's own effort")):
        r = subprocess.run(plain + extra, capture_output=True, text=True, env=env, timeout=60)
        check(r.returncode == 0 and want in r.stdout, label)
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", "--spec", "astra:high sol:fast")
    check(code == 0 and "Reviewers astra (high, standard), sol (max, fast); round limit 26" in out, "init takes --spec")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new", "--spec", "opus:fast")
    check(code == 1 and "GPT models only" in out, "init refuses a bad --spec")
    mmr("stop", "--reason", "Next scenario.")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")
    check(code == 0 and "Reviewers terra (max, standard), opus (xhigh); round limit 26" in out,
          "plain init uses the new defaults, with fast mode off")

    # Several Claude reviewers, each its own Agent model.
    mmr("stop", "--reason", "Next scenario.")
    code, out = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new",
                    "--spec", "opus:high fable sonnet:low code:35 spare:4")
    check(code == 0 and "Reviewers opus (high), fable (xhigh), sonnet (low); round limit 43" in out,
          "Claude-only panel saved")
    state = json.loads((run_dir() / "run.json").read_text())
    check(state["caps"] == {"code": 35, "docs": 2, "final": 2} and state["max_rounds"] == 43,
          "the run stores its Code cap and limit")
    code, out = mmr("next", "--phase", "code")
    check(code == 0 and "Claude Agent opus: model opus, effort high" in out
          and "Claude Agent fable: model fable, effort xhigh" in out
          and "Claude Agent sonnet: model sonnet, effort low" in out, "next lists every Claude Agent")
    for who in ("opus", "fable", "sonnet"):
        (rd(1) / f"{who}.answer.md").write_text("NO BLOCKING ISSUES.")
    code, out = mmr("claude-result", "--seconds", "30")
    check(code == 1 and "--reviewer" in out, "2+ Claude reviewers need --reviewer")
    code, out = mmr("claude-result", "--reviewer", "haiku", "--seconds", "30")
    check(code == 1 and "isn't a Claude reviewer on this run" in out, "unchosen Claude reviewer refused")
    check(mmr("claude-result", "--reviewer", "fable", "--seconds", "30")[0] == 0, "Fable result saved")
    meta = json.loads((rd(1) / "fable.a1.meta.json").read_text())
    check(meta["model"] == "fable" and meta["effort"] == "xhigh", "meta records Fable's model and effort")
    code, out = mmr("barrier")
    check(code != 0 and "opus" in out and "sonnet" in out, "barrier waits for every Claude reviewer")
    mmr("claude-result", "--reviewer", "opus", "--seconds", "30")
    mmr("claude-result", "--reviewer", "sonnet", "--seconds", "30")
    check(mmr("barrier")[0] == 0, "barrier passes with every Claude answer")
    check(mmr("close")[0] == 0, "Claude-only round closes")
    check("| fable |" in mmr("report")[1], "report lists Fable")

    # Runs started in the same second get distinct folders.
    mmr("stop", "--reason", "Next scenario.")
    first = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")
    mmr("stop", "--reason", "Next scenario.")
    second = mmr("init", "--reviewers", "terra,opus", "--base", "main", "--intent-file", str(intent), "--new")
    runs = [[l for l in out.splitlines() if l.startswith("Run:")] for _, out in (first, second)]
    check(first[0] == 0 and second[0] == 0 and runs[0] and runs[0] != runs[1], "back-to-back runs both start")
    picker_tests(tmp)
    print(f"All {passed} checks passed.")


if __name__ == "__main__":
    main()
