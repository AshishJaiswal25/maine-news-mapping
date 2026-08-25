# Git, in plain language

This file is for reading the project's history and undoing things safely.
It assumes no prior git knowledge.

## What git is doing here

Every commit is a save point for the whole project.
Nothing is ever really lost once it is committed, which is what makes it safe to experiment.

Before this repository had git, five thousand lines of working code existed only as files on one laptop.
That is the problem this solves.

## Seeing where things stand

```bash
git log --oneline          # the list of save points, newest first
git status                 # what has changed since the last save point
git show <id>              # everything one save point changed
git diff                   # changes not yet saved
```

`<id>` is the short code at the start of a `git log --oneline` line, for example `e11407b`.

## Undoing things

These are ordered from safest to most destructive.

**Look at an old version without changing anything.**

```bash
git show e11407b:src/geo/tiger.py
```

**Throw away uncommitted changes to one file.**
This cannot be recovered, so check `git diff` first.

```bash
git restore src/geo/tiger.py
```

**Undo a commit but keep the changes as uncommitted edits.**
Use this when a commit was premature or mixed two unrelated things together.

```bash
git reset --soft HEAD~1
```

**Undo a commit and discard its changes entirely.**

```bash
git reset --hard HEAD~1
```

**Reverse a commit from the middle of history.**
This makes a new commit that undoes the old one, which is safer than rewriting history.

```bash
git revert e11407b
```

## If something looks broken

Find the last save point where things worked, and go look at it:

```bash
git log --oneline
git stash                  # park current changes out of the way
git checkout e11407b       # visit that save point
# ... look around, run the tests ...
git checkout main          # come back to the present
git stash pop              # get the parked changes back
```

`git checkout <id>` puts you in a read-only visit to the past.
Git will say "detached HEAD", which sounds alarming and is not.
It just means you are looking at history rather than standing on the branch.

## Conventions used in this repository

One concern per commit.
An incidental fix gets its own commit, so it can be reverted without losing the real work.

Lint, types, and tests pass before every commit:

```bash
.venv/bin/ruff check .
.venv/bin/mypy src main.py
.venv/bin/python -m pytest
```

Commit messages start with a scope and an imperative verb, for example `geo: ingest Maine municipal boundaries`.
No co-author trailers, and no tool or agent names in messages.

`.env` is never committed.
`.env.example` is kept current instead.
If a secret is ever committed by accident, treat it as public and rotate it, because deleting it later does not remove it from history.

## What is deliberately not committed

Anything reproducible or machine-specific, listed in `.gitignore`:

- `.venv/`, caches, and `__pycache__/`
- `logs/` output
- `data/geo/`, the downloaded boundary set, which is rebuilt with `python main.py geo fetch`
