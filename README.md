<p align="center">
  <img src="assets/demo.svg" alt="adria-bt skills in a terminal, six real examples: installing the plugin, setting it up, creating the tickets of a spec in Jira, starting a ticket from a client's branch, opening its pull request, and filling the timesheet" width="560">
</p>

# Skills for Real Engineers at ADRIA-BT

My Claude Code skills for the teams of [Adria Business & Technology](https://adria-bt.com) (ADRIA-BT), who work on Jira, Bitbucket and MyTime. They do the work around the code: the ticket, the branch, the commit message, the pull request, the timesheet.

Coding agents write code well. They are bad at everything a team has agreed around it: which epic a ticket goes under, how a branch is named in this repository, where Friday's hours go. They guess, and a wrong guess in Jira is someone else's cleanup.

adria-bt skills learns those conventions from Jira and from each repository's history, then every skill follows them. Each skill is small and ends by proposing the next command. Nothing reaches Jira, git or MyTime without your yes.

## Installation (30-second setup)

You need [Claude Code](https://claude.com/claude-code), Python 3.9 or later, and git.

### 1. Get the plugin

<details open>
<summary><strong>With npx</strong></summary>

```bash
npx github:aimranee/adria-bt-skills
```

Run it again to update.

</details>

<details>
<summary><strong>With Claude Code's own commands</strong></summary>

```bash
claude plugin marketplace add aimranee/adria-bt-skills
claude plugin install adria-bt@aimranee
```

</details>

### 2. Run `/adria-bt:setup`

Open Claude Code in any folder and run it once. It covers every project you work in. It will:

- Ask which email you sign in to Jira with, recommending the one it found
- Ask you to create an API token and copy it. It reads the clipboard, so the token never appears in the chat
- Read which Jira projects your token reaches, and your teams and role from MyTime
- Show you a draft, and write it once you approve. You pick an answer or type your own

It does not ask which project or epic you work on, since that changes from one feature to the next: `/adria-bt:spec` asks it for each feature. Each repository's commit and branch conventions are read from its git history.

<details>
<summary>What that looks like</summary>

```text
> /adria-bt:setup

Which email do you sign in to Jira with?
  1. imrane.essakhi@adria-bt.com (Recommended)   your Claude account, and its domain matches the Jira site
  2. Another address
  3. Type something else

> 1

Create a token with the "Create API token" button and copy it. Is it copied? Do not paste it here.
  1. Done
  2. I need help
  3. Type something else

> 1

Stored the Jira token for Aimrane Essakhi. Here is the draft, nothing is written yet:

- Projects you can reach: SHOP, BILLING, PORTAL
- Role: developer
- Ticket language: each project's own
- Ticket detail: full

Write this configuration? You can also type any line to change.
  1. Write the configuration (Recommended)
  2. Write nothing
  3. Type something else

> 1

Setup is complete.
```

</details>

### 3. That's it

Whenever you wonder what comes next, type `/adria-bt:ask-aimrane`.

### Staying up to date

A new version reaches you only when you update. Either way works:

- **Turn on auto-update once.** In Claude Code, type `/plugin`, open **Marketplaces**, pick `aimranee` and switch auto-update on. New versions then install by themselves shortly after a session starts.
- **Or update when you choose**, by running `npx github:aimranee/adria-bt-skills` again.

After an update, the next session says so in one line, with a link to what changed. To hear about releases by email, open this repository on GitHub and choose **Watch**, **Custom**, **Releases**.

## One Ticket, Start To Finish

The same example all the way: Aimrane wants accountants to export the month's invoices.

| You type | You get |
|---|---|
| `/adria-bt:challenge export the month's invoices as CSV` | Rounds of numbered questions, each with a recommended answer. `yes to all` accepts the round. |
| `/adria-bt:spec` | Where the work goes, answered with `Create new tickets` and `SHOP-10 Storefront`, then `.scratch/invoice-csv-export/spec.md`, on your machine only. |
| `/adria-bt:tickets` | The tickets as Jira will show them, a dry run, then after your yes:<br>`created SHOP-142: Storefront: Export invoices as CSV`<br>`created SHOP-143: Storefront: Add the Export button` |
| `/adria-bt:start SHOP-142` | The branch `feature/SHOP-142-export-invoices-as-csv`, and the ticket moved to In Progress. |
| `/adria-bt:implement` | The ticket built test-first, reviewed, and committed as<br>`SHOP-142: Add the CSV export endpoint` |
| `/adria-bt:pr` | The branch pushed, the link that opens the pull request, its title and description ready to paste, and the ticket moved to review. |
| `/adria-bt:mytime` | The week's gaps (`gaps up to 2026-12-18: 2026-12-17 4h, 2026-12-18 8h`), entries proposed from your commits and tickets, written after your yes, and the week submitted when you ask. |

The ticket key is written once, by Jira. After that no one types it, and it is the same everywhere.

### When The Ticket Already Exists

A ticket from your manager or from support needs no new one. Nothing is created, and the ticket's text is never changed.

- **It fits one session**: `/adria-bt:start <KEY>`, then `/adria-bt:diagnose` if it is a bug nobody can explain, `/adria-bt:implement` and `/adria-bt:pr`. For a support ticket, `/adria-bt:pr` also drafts a reply to the client. You post it, or not.
- **It is bigger, or the feature covers several**: `/adria-bt:spec` asks which tickets, and `/adria-bt:tickets` splits the work into local tickets, in `.scratch/<feature>/tickets.md` on your machine. Each `/adria-bt:implement` builds the next one. All those under one Jira ticket share its branch and its pull request.

The ticket has to be assigned to you in Jira before it can be moved or take hours.

## Why These Skills Exist

### #1: The ticket landed in the wrong place

**The Problem**. An agent with Jira access creates a ticket where it thinks best: the wrong epic, no title prefix, not in the sprint, assigned to nobody. Someone has to find it and fix it.

**The Fix** is [`/adria-bt:tickets`](./skills/tickets/SKILL.md). You choose the project and epic once per feature, in [`/adria-bt:spec`](./skills/spec/SKILL.md), from the epics your own tickets are in. The tool can then only create standard tickets such as a story or a bug, under that one open epic, with its title prefix, in the active sprint unless you choose otherwise, assigned to you. You approve the text you see, and Jira receives exactly that text.

### #2: The agent built something else

**The Problem**. You described the feature in two lines, the agent filled the gaps with guesses, and you found out at review.

**The Fix** is [`/adria-bt:challenge`](./skills/challenge/SKILL.md), then [`/adria-bt:spec`](./skills/spec/SKILL.md). It reads the code for the facts, and asks you only the decisions, in rounds. What nobody decided is listed as open instead of being invented. When the words themselves are not settled, [`/adria-bt:challenge-with-docs`](./skills/challenge-with-docs/SKILL.md) is the same challenge with a memory: it reads each repository's glossary and decision records first, and writes them as your answers settle them.

### #3: The branch and the commit ignore the convention

**The Problem**. Every repository has its own way to name a branch and write a commit subject, and an agent imitates the last few commits, including the bad ones.

**The Fix**. Each repository's convention is worked out from its whole recent history, or stored when you set it yourself. [`/adria-bt:start`](./skills/start/SKILL.md) and [`/adria-bt:implement`](./skills/implement/SKILL.md) get every name from it, and a hook warns when a commit message does not fit:

```text
$ adria commit check --message "added the button"
warning: the subject does not fit the commit template of shop-api, "{key}: {summary}"; for example "SHOP-123: Say what changed"
warning: the subject has no ticket key
```

### #4: The work started from the wrong branch

**The Problem**. One product, one branch per client or release: `develop`, `acme/develop`, `acme/release2`. An agent starts everything from `develop`, so a client's fix is built on code that client does not have.

**The Fix**. The branch you are on decides. [`/adria-bt:start`](./skills/start/SKILL.md) starts the ticket from it, shows you which one before creating anything, and points out when the ticket names another client. [`/adria-bt:code-review`](./skills/code-review/SKILL.md) compares with that branch, and [`/adria-bt:pr`](./skills/pr/SKILL.md) opens the pull request back to it. There is nothing to configure. When the names or the history do not settle it, you are asked once.

### #5: The agent wrote to Jira on its own

**The Problem**. One wrong call can close a ticket, rewrite an epic, or submit a timesheet that cannot be taken back.

**The Fix**. The skills never call Jira or MyTime themselves. They go through one small command line tool that checks its rules first and refuses the whole request when one is broken:

- **It can** create stories and bugs, link blockers, move your own ticket to in progress or in review, log your hours, and submit your week.
- **It cannot** touch an epic, create a sub-task, move a ticket to done, move someone else's ticket, or update or delete anything. It creates no ticket in a project you closed to new ones, nor in a service desk unless you allow it.
- Every write has a dry run that prints the exact requests. Creating tickets, logging hours and submitting a week also need the fingerprint that dry run printed, so what is sent is what you approved.

These rules stop mistakes. They are not a security boundary: an agent with a shell could still call Jira directly.

### #6: The timesheet is Friday's chore

**The Problem**. You rebuild the week from memory, one entry at a time.

**The Fix** is [`/adria-bt:mytime`](./skills/mytime/SKILL.md). It reads the week, finds the days under 8 hours, and proposes entries from your commits and your tickets. You approve the table, it writes exactly that, and it submits the week only when you ask.

## Reference

**User-invoked** skills run only when you type them, because they change something: Jira, a branch, a commit, the timesheet. **Model-invoked** skills can also be reached for by the agent when the task fits.

**User-invoked**

- **[challenge-with-docs](./skills/challenge-with-docs/SKILL.md)**: The challenge, reading each repository's glossary and decision records first and writing them as it goes.
- **[spec](./skills/spec/SKILL.md)**: Choose the existing tickets, or the project and epic for new ones, and write the conversation up as a spec in `.scratch/<feature>/spec.md`.
- **[tickets](./skills/tickets/SKILL.md)**: Split a spec or a conversation into new Jira tickets, or into local tickets under existing ones, after you approve.
- **[start](./skills/start/SKILL.md)**: Pick one of your tickets, create its branch in the repositories it touches, move it to in progress.
- **[implement](./skills/implement/SKILL.md)**: Build the ticket on its branch, or its next local ticket, test-first, then review and commit it.
- **[pr](./skills/pr/SKILL.md)**: Push the branch, write the pull request title and description, move the ticket to review.
- **[mytime](./skills/mytime/SKILL.md)**: Fill the gaps in your timesheet from your commits and tickets, and submit a full week when you ask.

**Model-invoked**

- **[setup](./skills/setup/SKILL.md)**: Configure the pack once for every project: token, profile, ticket language and detail. Safe to run again.
- **[ask-aimrane](./skills/ask-aimrane/SKILL.md)**: Ask which command fits where you are. The map of the pack.
- **[challenge](./skills/challenge/SKILL.md)**: Put an idea, a plan or a spec through hard questions until nothing is left assumed.
- **[tdd](./skills/tdd/SKILL.md)**: The red-green-refactor loop, one behaviour at a time.
- **[diagnose](./skills/diagnose/SKILL.md)**: A disciplined loop for a bug whose cause is not known.
- **[code-review](./skills/code-review/SKILL.md)**: Review a branch on two axes: the repository's standards, and the ticket.
- **[domain-modeling](./skills/domain-modeling/SKILL.md)**: Keep the glossary and the decision records of a repository.

<details>
<summary><strong>The command line</strong></summary>

The skills call these for you. They are useful on their own too.

```text
adria status                              what is configured, and what is missing
adria setup [--dry-run]                   configure the pack, once for every project
adria auth email | open jira | status     the Jira email, the token page, a check of the stored token
adria auth set jira --from-clipboard --email you@company.com
adria project list                        the Jira projects you can reach
adria project show KEY                    a project's stages, ticket types and sprints
adria project setup KEY [--fresh]         change them, or detect them again
adria project setup KEY --set create=never   create no ticket in this project
adria epic list [--project KEY]           the epics your tickets are in, with their title prefixes
adria repo set --commit T --branch T      store a repository's conventions instead of reading its history
adria ticket mine | get KEY [--comments all]
adria ticket create PLAN.json --dry-run   then: --approved <fingerprint>
adria ticket move KEY doing|review [--dry-run]
adria branch KEY                          the branch name for a ticket, per repository
adria base                                the branch each repository's work starts from and goes back to
adria commit message KEY --summary TEXT   the commit subject, per repository
adria commit check --message TEXT         warns when a message does not fit
adria pr link [--ticket KEY]              the link, title and push state of each pull request
adria mytime week                         my entries, the days under 8h, what is submitted
adria mytime log PLAN.json --dry-run      then: --approved <fingerprint>
adria mytime submit --dry-run             then: --approved <fingerprint>
adria mytime leave [holiday=KEY]          the leave tickets: holidays, vacation, sick days, travel, parental leave
adria mytime leave --find vacation        search Jira for the shared ticket of a kind (read-only)
```

Exit codes: `0` done, `1` usage, `2` refused and nothing written, `3` error and nothing written, `4` partly written, or sent with an unknown outcome.

</details>

<details>
<summary><strong>When something goes wrong</strong></summary>

| You see | Do this |
|---|---|
| `Jira refused the token (HTTP 401)` | Check the email is the one you sign in to Jira with, and that the token came from "Create API token", not "with scopes". |
| `Jira rejected the stored token (HTTP 401)` | The token expired or was revoked. Run `/adria-bt:setup` and copy a new one. |
| `status: not ready, missing ...` | Run `/adria-bt:setup`. It fills in only what is missing. |
| `REFUSED, nothing written` | A rule was broken and nothing was sent. The reason is on the next line. |
| `PARTIAL, some changes were written` | Part of the request went through. The list shows what exists: check there before trying again. |
| `adria` is not found | Run `python <plugin folder>/cli/adria.py` with the same arguments. |

</details>

<details>
<summary><strong>Where your token and settings live</strong></summary>

Everything personal is in `~/.claude/adria-bt/` on your machine. Nothing personal is stored in this repository or in your product's repositories.

| File | Holds |
|---|---|
| `credentials.json` | Your Jira email and API token. |
| `profile.json` | Your account, role, language, ticket detail level and leave tickets. |
| `projects/<KEY>.json` | One Jira project: its statuses, ticket types, sprint field and language, detected the first time you use the project, and whether you closed it to new tickets. |
| `repos.json` | The commit and branch conventions you set yourself. The others are read from git history. |

Setup adds one rule to your Claude Code settings so the agent's file-reading tool cannot open the token file, and saves a backup of the settings file first.

</details>

## Status

An early version, used so far by its author only. The command line tool and its rules are tested (over 700 tests, none touching the network). Up to 0.2, every skill was played out, conversation and commands, against a simulated Jira and MyTime with real git, and graded by an independent reader.

Not proven yet:

- The skills as rewritten since: choosing the epic in the spec (0.3) and working under existing tickets (0.4). Their commands are tested, their conversations have not been played out.
- Moving a service-desk ticket and logging hours on one. The author holds none: try both as dry runs first.
- A real ticket creation and a real timesheet write through the plugin. Against the real services, both have only been dry-run.
- Submitting a week for a team whose lead MyTime records as an email address instead of an account. The tool proposes whoever received your last submitted week, by name, for you to confirm. With no such week, it is submitted in MyTime itself.
- The hooks firing in a live session, anything on macOS or Linux, and an install on a second machine.

## Credits

adria-bt skills was written by Aimrane Essakhi, for the teams of [Adria Business & Technology](https://adria-bt.com) (ADRIA-BT).

All rights reserved. You may install and use it: see [LICENSE](LICENSE). Third-party notices are in [NOTICE](NOTICE).
