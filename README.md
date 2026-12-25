# adria-bt

**From an idea to Jira tickets, without leaving Claude Code.**

adria-bt is a Claude Code plugin for teams that work with Jira, Bitbucket and MyTime. It questions your idea until it holds, writes the spec, splits it into tickets and creates them in Jira: under the right epic, with the right title prefix, in the current sprint, assigned to you.

<p align="center">
  <img src="docs/demo/demo.svg" alt="adria-bt in three steps: install the plugin, run setup, turn an idea into Jira tickets" width="800">
</p>

<p align="center"><sub>Illustration. The user is the author; the project, epic and tickets are invented.</sub></p>

## Contents

- [Quick start](#quick-start)
- [The skills](#the-skills)
- [What it does in Jira, and what it never does](#what-it-does-in-jira-and-what-it-never-does)
- [Your token and your settings](#your-token-and-your-settings)
- [When something goes wrong](#when-something-goes-wrong)
- [Command line reference](#command-line-reference)
- [Project status](#project-status)
- [Development](#development)
- [Credits and licence](#credits-and-licence)

## Quick start

You need [Claude Code](https://claude.com/claude-code), Python 3.9 or later, git, and your Jira account. Tested on Windows.

### 1. Install the plugin

Once per machine, in a terminal:

```
claude plugin marketplace add aimranee/adria-bt-skills
claude plugin install adria-bt@aimranee
```

### 2. Set up your product folder

Open the folder that holds your product's repositories in Claude Code, then type:

```
/adria-bt:setup
```

Setup does the work and asks you very little:

1. It opens the Jira page where you create an API token. Copy the token and reply `done`. The token is read from the clipboard, so it never appears in the chat.
2. It works out your project, module, epic, role, sprint field and each repository's commit and branch conventions, from Jira, MyTime and your git history.
3. It asks only what it could not work out, shows a summary, and writes the configuration when you say yes.

It ends on `status: ready`. It is safe to run again: it keeps what is already configured and fills in only what is missing.

### 3. Turn an idea into tickets

```
/adria-bt:challenge  let users export the report as PDF
/adria-bt:spec
/adria-bt:tickets
```

| Step | What happens | What you do |
|---|---|---|
| `challenge` | Rounds of numbered questions, each with a recommended answer, until nothing is left assumed. | Answer. `yes` accepts a recommendation. |
| `spec` | Writes the spec to `.scratch/<feature>/spec.md`. It stays on your machine. | Read it. |
| `tickets` | Shows the tickets exactly as Jira will show them, with their blockers, then a dry run. | Say `yes` to create them. |

Nothing reaches Jira before that last `yes`.

## The skills

| Skill | Use it to |
|---|---|
| `/adria-bt:setup` | Configure a product folder. Safe to run again. |
| `/adria-bt:challenge` | Stress-test an idea, a plan or a spec with hard questions. |
| `/adria-bt:spec` | Turn the conversation into a written spec. |
| `/adria-bt:tickets` | Split a spec into Jira tickets and create them after you approve. |

Tickets are written in your language (French or English) and at your level of detail: `full` (what, acceptance criteria, blocker links) or `light` (a title and two lines). Both are chosen during setup.

## What it does in Jira, and what it never does

Every write goes through one small command line tool that checks its rules before it sends anything. A request that breaks a rule is refused whole.

**It does**

- Create stories and bugs under your module's epic, with the module's title prefix, assigned to you, in the active sprint.
- Link tickets that block each other.
- Move one of your own tickets to "in progress" or "in review".

**It never does**

- Create or change an epic, or create a sub-task.
- Move a ticket to done, or move a ticket that is not yours.
- Update or delete anything.

Every write has a `--dry-run` that prints the exact requests and sends none. If a write fails halfway, the tool says what now exists in Jira and what is uncertain, and it does not retry on its own.

These rules stop mistakes. They are not a security boundary: see [docs/design.md](docs/design.md).

## Your token and your settings

Everything personal lives in `~/.claude/adria-bt/` on your machine. Nothing personal is stored in this repository or in your product's repositories.

| File | Holds |
|---|---|
| `credentials.json` | Your Jira API token. |
| `profile.json` | Your account, role, language and ticket detail level. |
| `projects/<KEY>.json` | One Jira project: its statuses, ticket types, sprint field and modules. |
| `repos.json` | Each repository's commit and branch conventions. |

Setup adds one rule to your Claude Code settings so the agent's file tools cannot open the token file, and saves a backup of the settings file first.

## When something goes wrong

| You see | Do this |
|---|---|
| `Jira rejected the stored token (HTTP 401)` | The token expired or was revoked. Run `/adria-bt:setup` and copy a new one. |
| `status: not ready, missing ...` | Run `/adria-bt:setup`. It fills in only what is missing. |
| `REFUSED, nothing written` | A rule was broken and nothing was sent. The reason is on the next line. |
| `PARTIAL, some changes were written` | Part of the request went through. The list shows what exists; check Jira before trying again. |
| `adria: Python 3.9 or later is required` | Install Python 3.9 or later and make sure `python` runs it. |
| `adria` is not found | Run `python <plugin folder>/cli/adria.py` with the same arguments. |

## Command line reference

The skills call these for you. They are useful on their own too.

```
adria setup [PATH] [--dry-run]        configure a product folder
adria status [PATH]                   what is configured and what is missing
adria context [PATH] [--json]         who and where I am, from local files only
adria auth open jira                  open the page where the API token is created
adria auth set jira --from-clipboard  check the copied token, store it, clear the clipboard
adria auth status                     check the stored token
adria sprint active PROJECT           the project's active sprint
adria ticket mine                     my open tickets
adria ticket get KEY                  one ticket with its description
adria ticket create PLAN.json [--dry-run]
adria ticket move KEY doing|review [--dry-run]
```

Exit codes: `0` done, `1` usage, `2` refused and nothing written, `3` error and nothing written, `4` partly written.

## Project status

An early version, used so far by its author only.

| Part | State |
|---|---|
| Command line tool, guarded Jira writes | Built and tested |
| `setup` | Built, run for real on two products |
| `challenge`, `spec`, `tickets` | Built |
| Branches, pull requests, commit check | Planned |
| MyTime timesheet | Planned |

Not yet proven: a real ticket creation (every write has only been dry-run), the skills running from an installed plugin, and an install on a second machine. The full list is in [docs/design.md](docs/design.md).

## Development

Standard library only; no dependencies to install.

```
python -m unittest discover -s tests -t .
python cli/adria.py --help
python docs/demo/make_demo.py     # rebuild the animation above
```

Tests never touch the network. The rules for contributing are in [CLAUDE.md](CLAUDE.md), and the reasons behind the design are in [docs/design.md](docs/design.md).

## Credits and licence

Written by Aimrane Essakhi. Private repository, all rights reserved: see [LICENSE](LICENSE).

The `challenge`, `spec` and `tickets` skills are adapted from Matt Pocock's MIT-licensed skills pack, credited in [NOTICE](NOTICE).
