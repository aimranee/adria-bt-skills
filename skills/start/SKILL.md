---
name: start
description: Pick one of your Jira tickets, create its branch in the right repositories and offer to move it to doing.
disable-model-invocation: true
---

Take one ticket from the user's list to a branch ready to work on. You look things up and recommend; the user picks the ticket, the repositories and the move.

## Calling the CLI

Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead. Unless a step says otherwise, an exit other than 0 means: show the output and stop.

## Asking the user

One question, one answer, then the next, in the user's language. Word it so "yes" accepts the recommendation (in French, `Recommandation :`):

```
**<question>**

Recommended: <answer>, <why, in a few words>
```

## 1. Read the context

Run `adria context --json`. When `ready` is false, show the user each entry of `missing`, suggest `/adria-bt:setup`, and stop. The steps below use `project.key`, `project.stages`, `module.titlePrefix` and `repos`.

## 2. Pick the ticket

- **The user passed a key**: take it.
- **No key**: run `adria ticket mine --project <project.key>`. Show the tickets whose status is `project.stages.todo`, those with this module's title prefix first, each with the `(blocked by <KEY>)` that ends its line, if any. Then ask whether to start the one you recommend, by key and title: one that is not blocked, and among those one that blocks another of the user's tickets. Give that as the reason ("it unblocks DEMO-14"); when nothing sets the tickets apart, take the first and say so. A blocker in `project.stages.review` still blocks, since its code can change until it is done. None left to start: say so, show what is already under way, and stop. All of them blocked: say so with what each one waits for, and stop; the user can still name one.

Run `adria ticket get <KEY>` and state its title, unless it is already on screen. For each `blocked by:` line, run `adria ticket get` on that key. The blockers that have not reached `project.stages.done` are open: name them with their status, and ask one question.

- **Another ticket can start**: ask whether to start that one instead, recommending yes, and name it in the question. Take the blocker when it is the user's, in `project.stages.todo` and not blocked itself, else one from their list that is not blocked.
- **None can**: ask whether to wait for the blocker, recommending yes.

The reason to give is that the blocker's code is not final, and not in the base branch yet when it is in review. On a no, go on with the ticket the user chose. On a yes to waiting, say that nothing was started, give `/adria-bt:start <KEY>` with the real key for when the blocker is done, and stop.

## 3. Choose the repositories

Run `adria branch <KEY>`. It prints the ticket, then one `<repository>: <branch>` line for each repository.

- A `warning:` line (the ticket is not the user's, or belongs to another module): show it and ask whether to pick another ticket instead, recommending yes.
- A `missing:` line: a `{placeholder}` is still in the name. For the sprint, ask for its number and run it again with `--sprint <N>`. For the summary, propose a few words to put in its place.
- `no branch template stored`: suggest `/adria-bt:setup`, and stop.
- The user wants another type word in the name: run it again with `--type <word>`.

A ticket often touches only one of the repositories, and an unused branch is clutter for the whole team. Read the ticket, look at the code it concerns, and choose the ones the work needs. Your reason is one clause taken from the ticket ("it only changes the export file"), not a walk through the code you read. Ask nothing yet: the choice is part of the question in step 4.

## 4. Create the branches

Run git in each chosen repository with `git -C "<folder>"`. The folder is the product folder or one of its immediate sub-folders: the one whose `origin` is that repository.

Look first, in every chosen repository, before asking or changing anything:

1. `git fetch origin`, so the branch starts from the current tip. When it fails, show git's message and stop: a branch cut from an old base brings conflicts later.
2. A branch this ticket already has, to switch to instead of creating a second. When it is the one checked out, that repository is ready: skip the checks below.
   - The name from step 3 carries the key: `git branch --all --list "*<KEY>*"`. Compare the whole key: the pattern for `DEMO-1` also matches `DEMO-12`.
   - It carries no key, because this repository's convention has none: `git branch --all --list "<branch>" "*/<branch>"`, with that exact name.
3. The base: `develop` when `git rev-parse --verify --quiet origin/develop` succeeds, else the default branch that `git remote show origin` names as `HEAD branch`.
4. `git status --porcelain`. Uncommitted changes are the user's work: list the files and ask whether they will commit or stash them first, recommending yes. Wait for "done", then check again. When they say the changes are for this ticket, go on: `git switch` takes them along, or refuses and leaves them as they are. On a plain no, leave that repository out. Stashing or discarding is theirs to do.

When every chosen repository is ready, say so and go to step 5. Otherwise ask one question that carries the whole plan, and recommend yes with the reason from step 3:

- One repository: "Create `<branch>` in demo-backend, from `origin/develop`?", or "Switch to `<branch>` in demo-backend, which already exists?"
- Several: first one line each, `<repository>: create <branch> from origin/<base>` or `<repository>: switch to <branch>, which already exists`, then "Go ahead with these?"
- The ticket does not settle which repositories: the same question on your choice, with the alternative in one line underneath.

On a yes, or on the user's own choice of repositories once these checks pass there too:

- New branch: `git switch --no-track -c <branch> origin/<base>`. `--no-track` matters: otherwise the branch follows the base, and a later plain `git push` or `git pull` can act on it.
- Existing branch: `git switch <branch>`.

If git refuses in one repository, show its message, say which branches do exist, and stop.

## 5. Offer the move to `doing`

Run `adria ticket move <KEY> doing --dry-run`. When it says the ticket is already there, go to step 6. Otherwise show the `would move to` line and ask whether to move it, recommending yes, so the team sees it is taken. Only on a yes, run `adria ticket move <KEY> doing`. On a no, go to step 6.

Whichever way the move goes, the branches stay:

- **Exit 2 or 3**, on the dry run or the real call: nothing was written. Show the reason as it is, and leave the move to the user in Jira.
- **Exit 4**: the move was sent and its result is not certain. Show the output and ask the user to look at the ticket in Jira. Do not send it again.

## 6. Next

Say in a line or two which branch is checked out in which repository, and, once, where the ticket stands. After a no in step 5, that one sentence also says how to move it later: in Jira, or with `/adria-bt:start <KEY>` again, which finds the branch in place and offers the move. Then propose the next step and stop:

- `/adria-bt:implement <KEY>` builds the ticket on this branch, test first.

Tell the user to start it by typing the command: a "yes" starts nothing.
