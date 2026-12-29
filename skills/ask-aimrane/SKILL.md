---
name: ask-aimrane
description: Map of the adria-bt skills, to recommend the next command and answer questions about the pack. Use when the user says "ask aimrane", is lost or asks what to do next ("what next", "which command", "je fais quoi maintenant"), asks what adria-bt can do or how to do something with it ("how do I", "aide adria-bt"), or wants something on Jira, Bitbucket or MyTime that no other adria-bt skill fits.
---

Tell the user which command to type next, or answer their question about the pack. This skill only reads: it changes nothing in Jira or git, and the user starts the command. The first read of a project stores its statuses on this machine.

Before stating what a skill does, or that a step can be skipped, read `${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md`: the summaries here are for orientation only. When that file does not exist, the skill is not in the installed version: say so, and recommend the nearest step that is.

## The main route: idea → pull request → timesheet

1. **`/adria-bt:setup`**, once per machine and for every project: Jira token, profile, ticket language and detail. Safe to run again.
2. **`/adria-bt:challenge`** puts the idea through rounds of hard questions until nothing is left assumed. It works before setup too. **`/adria-bt:challenge-with-docs`** is the same challenge, reading the glossary and the decision records first and writing them as it goes: prefer it when the words for the thing are not settled, when the repository has a glossary to respect, or to document a repository that has none.
3. **`/adria-bt:spec`** writes the settled conversation up in `.scratch/<feature>/spec.md`, which stays on this machine, and asks which Jira project, epic and title prefix its tickets go under. **Small work skips it**: go from `challenge` straight to `tickets`, which asks the same.
4. **`/adria-bt:tickets`** splits the spec or the conversation into Jira tickets under that epic, and creates them once approved.
5. Then, for each ticket:
   - **`/adria-bt:start`** creates its branch in the repositories it touches and offers the move to `doing`.
   - **`/adria-bt:implement`** builds it test-first, reviews it and commits it.
   - **`/adria-bt:pr`** pushes the branch, writes the title and description, gives the link to open the pull request, and offers the move to `review`.
6. **`/adria-bt:mytime`**, at the end of the week, fills the timesheet from your tickets and submits it when you ask.

Two ways to join later: **a ticket that already exists**, in any project, goes straight to `start` with no spec, and **a bug** goes to `diagnose` first.

Keep `challenge`, `spec` and `tickets` in one conversation, since each builds on what was said before it. Start a fresh one for each ticket: it carries what the work needs.

## Underneath

The other skills call on these, and a user can call them directly.

- **`/adria-bt:tdd`**: the red-green loop, to build one behaviour test-first.
- **`/adria-bt:diagnose`**: the diagnosis loop, for a bug whose cause is not known.
- **`/adria-bt:code-review`**: a review on two axes, the repository's standards and the ticket.
- **`/adria-bt:domain-modeling`**: the glossary and the decision records.

## Recommending the next command

Run `adria status` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" status` instead. On an `error:` line, show it and stop.

- `status: not ready`: recommend `/adria-bt:setup`, and say in one line what is missing, in the user's words: the Jira token, your profile. Leave out what setup handles by itself, such as the credentials protection.
- `status: ready`: go down the table, reading only what the next row needs, and stop at the first row that fits. What the user says and what this conversation already did count for more than what the files show.

| Where the user is | Next |
|---|---|
| Something is broken and the cause is not known | `diagnose` |
| They name a ticket that has no branch checked out | `start <KEY>` |
| They ask about their hours or the week's timesheet | `mytime` |
| A repository is on a ticket's branch, with uncommitted changes or no commit of its own yet | `implement <KEY>` |
| The same, committed, and `adria ticket get <KEY>` does not show the `review` status yet | `pr` |
| A challenge has just settled | `spec`, or `tickets` when the work is small |
| A `.scratch/*/spec.md` exists and `adria ticket mine` shows no ticket for it | `tickets` |
| They have open tickets and no new idea | `start` |
| Anything else | `challenge` |

For the branch, run `adria base`, which prints each repository's branch and its base, then `git status --porcelain` and `git log --oneline origin/<base>..HEAD` in each repository. A `(shared)` branch is not a ticket's. When it says there is no git repository here, `start`, `implement` and `pr` cannot run from this folder: before giving one of them, ask the user to reopen Claude Code in the folder that holds the product's repositories. The `review` status is the one `adria project show <KEY> --json` gives under `stages`, for the project in the ticket's key. The spec is in the product folder, which is the working folder. Look in the parent folder only when the working folder is itself one repository of several. When a Jira read fails or no base is given, go by the rest.

## Answering

Answer in the user's language, French or English, and keep it short: someone who asks "what now?" wants one command, not a tour. Give the one command, the reason in a few words, then the route with their place in bold:

> Recommended: `/adria-bt:implement DEMO-12`, you are on its branch in `demo-backend`, with uncommitted changes.
>
> setup → challenge → spec → tickets → start → **implement** → pr → mytime

In French, write it as a French developer would say it, not word for word from the English:

> Recommandation : `/adria-bt:implement DEMO-12`, vous êtes sur sa branche dans `demo-backend`, avec des modifications non commitées.

For a skill off the route, name the step it leads back to instead. Whenever you give a command, end by telling the user to start it by typing it: a "yes" starts nothing.

- **A question about the pack** ("can I skip the spec?", "comment je crée une branche ?"): answer it from the SKILL.md you just read, then give the command that does it. No status check is needed.
- **"What can adria-bt do?"**: this is when to show everything, as one table of command and purpose, the route first.
- **Where the pack comes from** ("who made this?", "c'est basé sur quoi ?", "what does adria-bt mean?"): read the Credits in `${CLAUDE_PLUGIN_ROOT}/README.md` for the author and `${CLAUDE_PLUGIN_ROOT}/NOTICE` for the skills it was adapted from, and answer from those two files only. For anything else, such as how it was built, say that they do not say. Call the pack "adria-bt skills", never just "adria-bt": ADRIA-BT is Adria Business & Technology (https://adria-bt.com), the company whose teams it is made for. No status check is needed.
- **Something the pack does not do**, such as moving a ticket to `done` or deleting one: say so plainly and where to do it by hand.
