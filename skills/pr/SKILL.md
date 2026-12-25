---
name: pr
description: Push your branch, prepare the pull request's link, title and description, and offer to move the ticket to review.
disable-model-invocation: true
---

Take a committed branch to an open pull request. You write and push; the user opens the pull request in the browser.

## Calling the CLI

Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead. Unless a step says otherwise, an exit other than 0 means: show the output and stop.

## Asking the user

One question, one answer, then the next, in the user's language. Word it so "yes" accepts the recommendation (in French, `Recommandation :`):

```
**<question>**

Recommended: <answer>, <why, in a few words>
```

## 1. See what is ready

Run `adria context --json`. When `ready` is false, show the user each entry of `missing`, suggest `/adria-bt:setup`, and stop.

Run `git -C "<folder>" fetch origin` in each repository (the product folder itself or its immediate sub-folders), then `adria pr link`, with `--ticket <KEY>` when the user passed a key and `--base <name>` when they named a destination. For each work branch it prints `<repository>: <branch> -> <base>`, then the `ticket:`, `title:`, `open:` and `pushed:` lines. On `nothing to open`, say so, propose `/adria-bt:start`, and stop. When it lacks something, get it and run it again with every option so far:

- `ticket: no <project.key> key in the branch name`: ask which ticket this is, offering those from `adria ticket mine --project <project.key>` whose status is `project.stages.doing`. Recommend the one the branch's commits name, else the first. Then `--ticket <KEY>`.
- A `missing:` line for the sprint: ask for its number, then `--sprint <N>`. `no base branch is found`: ask for it, then `--base <name>`.
- `no commit template stored`: suggest `/adria-bt:setup`, and stop.

One run is about one ticket. When the branches carry different keys, ask which one. `--ticket` puts its key on every repository, so leave out any whose branch or commits name another ticket. In each one left:

- `git status --porcelain`. Uncommitted changes to tracked files, or new files that belong to the ticket: list them, propose `/adria-bt:implement <KEY>` to commit them, and stop. Mention any other new file in one line and go on.
- `git log --oneline origin/<base>..HEAD`. Empty means there is nothing to review: leave that repository out.

Tell the user in one line which of the product's repositories are left out and why: on the base branch (`adria pr link` does not list those), nothing to review, or another ticket's work. When none is left, stop there.

## 2. Write the description

Read `adria ticket get <KEY>` and, in each repository, `git diff origin/<base>...HEAD`. Run the tests that cover the change and keep their output. If they fail, show the failure, propose `/adria-bt:implement <KEY>`, and stop.

Write one description per repository, in `ticket.language`, with this template:

```markdown
## Summary

<what changes for the user, in one to three sentences, then, if it helps, the smallest view that makes the key point clear>

## Evidence

- **Before:** <output, failing test run or screenshot>
- **After:** <output, passing test run or screenshot>

## Merge Danger

**Door:** <one-way or two-way>, <why, when it is one-way>

**Blast Radius:** <what could be affected if this goes wrong>
```

In French: `## Résumé`; `## Preuves` with `**Avant :**` and `**Après :**`; `## Risques du merge` with `**Retour arrière :**` (`simple` or `difficile`) and `**Périmètre touché :**`.

- **Summary**: skip preambles and keep it brief. The reviewer has the diff, so explain what it does not show instead of going file by file. The view is a few lines of pseudocode, a call tree or a `diff` sketch, as text in a fenced block, because that reads the same everywhere.
- **Evidence**: real output you got, trimmed to the lines that matter, with the command that gave it. Leave out **Before** when you have not seen the old behaviour fail. For a visual change, ask the user to add a screenshot when they paste.
- **Merge Danger**: a two-way door is cheap to roll back. A data migration, a deletion or a changed public contract is one-way. When the ticket spans several repositories, name the other pull request and say which must be merged first.

## 3. Push

Go by each `pushed:` line. `yes`: nothing to push there; when all say so, go to step 4. When it says the remote has commits this clone does not, show the line; if it also says `pull or rebase first`, stop, since the push would be rejected.

For the others, show each repository, its branch and the commits that will go up. Ask once whether to push, recommending yes. Only on a yes, run `git push -u origin <branch>` in each, with the branch named in full. Push only the ticket's branch, never the base, and never with force: others may already have the remote commits.

When a push is rejected, show git's message as it is, say which repositories were pushed, and stop. How to reconcile the branch is the user's decision.

## 4. Hand over the pull request

Say plainly that the link opens Bitbucket's form with the branches chosen, but that Bitbucket accepts no title or description through it, so those two are to be pasted. Then, for each repository, give three things:

1. The link from the `open:` line, on its own line. When it says no link is known, the host is not Bitbucket: ask the user to open the pull request from that host's own page, and name the two branches.
2. The title from the `title:` line, in its own code block.
3. The description, in its own code block, fenced with four backticks so the blocks inside it stay intact.

Ask the user to reply "done" once the pull request is open, or all of them when there are several. Wait for that reply.

## 5. Offer the move to `review`

Once the user says it is open, run `adria ticket move <KEY> review --dry-run`. When it says the ticket is already there, tell the user and go to step 6. Otherwise show the `would move to` line and ask whether to move it, recommending yes, so the team knows it is waiting for them. Only on a yes, run `adria ticket move <KEY> review`.

- **Exit 2 or 3**, on the dry run or the real call: nothing was written. Show the reason as it is, and leave the move to the user in Jira.
- **Exit 4**: the move was sent and its result is not certain. Show the output and ask the user to look at the ticket in Jira. Do not send it again.

## 6. Next

Say in a line or two what is in review and whether the ticket moved. Then propose the next step and stop:

- `/adria-bt:start` picks your next ticket and creates its branch.

Tell the user to start it by typing the command: a "yes" starts nothing.
