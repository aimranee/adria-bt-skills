---
name: mytime
description: Fill the gaps in your MyTime timesheet from the work you did, and submit a full week when you ask.
disable-model-invocation: true
---

Bring every weekday to exactly 8 hours in MyTime, then submit the week if the user wants it. Nothing here can be undone from the CLI: an entry cannot be edited or deleted, and a submitted week cannot be taken back. So you propose from evidence, the user approves what they see, and the CLI writes exactly that.

## Calling the CLI

Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead. Unless a step says otherwise, an exit other than 0 means: show the output and stop.

MyTime is slow: a week view can take over a minute. Give `mytime week`, `log` and `submit` a five-minute timeout, ten for the calls with `--approved`, and tell the user each time that you are reading or writing MyTime. When `mytime week` or a `--dry-run` fails on a timeout, tell the user and run it again once: neither writes anything, and MyTime is often slow only on the first call. Stop if it fails again. A call with `--approved` is never run again this way.

## Asking the user

One question, one answer, then the next, in the user's language. Word it so "yes" accepts the recommendation (in French, `Recommandation :`):

```
**<question>**

Recommended: <answer>, <why, in a few words>
```

## 1. Read the context

Run `adria context --json`. When `ready` is false, show the user each entry of `missing`, suggest `/adria-bt:setup`, and stop. The steps below use `user.name`, `project.key`, `project.stages` and `ticket.language`.

## 2. Read the weeks

Run `adria mytime week --json`: this week and the one before. For an older period, add `--weeks <N>` or `--until <YYYY-MM-DD>`. The `gaps` are the days to fill: keep them for step 3, which lists them once with what was found. Write dates for the user as `Tue 17 Nov` (`mar. 17 nov.` in French), except in CLI lines shown as they are. Say now only what applies:

- **A day over 8 h, or a gap that is not a whole number of hours**: it can only be put right in MyTime, and the week cannot be submitted before it is.
- **A gap in a week where a project is `submitted: true`**: leave that week out of the plan, and say it can only be completed in MyTime itself.
- **`submitted: null`**: the state is unknown, so show `problem` and never call it "not submitted".

When the user named a week to submit, only that week's gaps are filled. Mention the gaps of other weeks in one line and leave them: they do not stop step 6.

No gap left to fill: say so, with one line per week, submitted or not, naming the project only when the week has several. Go to step 6 when the user asked to submit, else to step 7.

## 3. Find what the days were spent on

Look before asking:

1. **Commits.** In each repository (the product folder itself or its immediate sub-folders), take the email from `git -C "<folder>" config user.email`, then run `git -C "<folder>" log --all --author="<email>" --since="<first gap> 00:00" --until="<last gap> 23:59" --date=short --format="%ad %S %s"`. The ticket key is in the subject or in the branch (`%S`). No commit at all: try the user's name, in case they commit under another address.
2. **Entries already logged** on the days around the gap, in the output of step 2.
3. **Tickets in progress**: `adria ticket mine --project <project.key>`, those whose status is `project.stages.doing` or `project.stages.review`. When days are still unexplained, run it without `--project`: a timesheet covers all the user's projects.

Run `adria ticket get <KEY>` on each ticket you plan to use, except a stored leave ticket. MyTime entries are refused on a ticket whose assignee is not the user. For a sub-task, use its parent Story when that one is the user's.

Show one list, a line per day to fill: the date, the hours missing, the holiday if any, then the tickets found and what points to them, or "nothing found". Today is on it even when the day is not over; say so. Only then ask what no evidence shows: "Were all of these ordinary working days, with no leave, sick day or travel?" Recommend yes, naming the public holiday as the exception when there is one. On a no, ask which days and what they were. When a gap has a holiday marked `(estimated)`, ask next whether that day really was the holiday.

**Leave tickets.** Holidays, vacation, sick days and travel go on shared tickets, and a public holiday needs its 8 hours too. Run `adria mytime leave` when one is needed. If the kind you need is `not set`, name that kind alone, not the whole output, and ask for its key without a recommendation, since you cannot know it: a colleague or last month's timesheet has it. Say in the question itself that without the key that day is left out and the other days go on, so the user knows that not having it is a fine answer. When step 2 shows entries of type `HORS_PRODUCTION` or `DEPLACEMENT`, list their tickets as a hint. Store the answer with `adria mytime leave <holiday|vacation|sick|travel>=<KEY>` and show the title it prints, so a wrong key is noticed. If the user does not have the key, leave those days out and go on.

## 4. Propose the entries

Show one table: day, ticket and title, hours, office or remote, description. The rules it follows:

- Each day ends at exactly 8 h, counting what is already logged, in whole hours.
- An entry already logged cannot grow: the missing hours of that day go on another ticket.
- Few tickets, two to five in a week, rather than a scatter.
- The description is one line in `ticket.language` saying what was done, drawn from the commits.
- Office or remote follows what the user's logged entries show. With nothing to follow, write office.
- **To confirm** marks each row that rests on no direct evidence: a day filled from the days around it, a place you assumed, today when it is not over.

Then ask one question: are these entries right? Recommend yes, which also accepts the rows to confirm. Anything else is a change: apply it, show only the days that changed, and ask again.

## 5. Dry run, then write

Write the plan as UTF-8 JSON to `adria-mytime-<first date>.json` in a temporary folder, outside every repository:

```json
{"entries": [{"date": "YYYY-MM-DD", "ticket": "DEMO-5", "hours": 8, "description": "<one line>", "type": "NORMAL"}]}
```

`type` is `NORMAL` for the office and `REMOTE` for remote work. On a stored leave ticket the CLI sets the type itself.

Run `adria mytime log "<plan>" --dry-run`.

- **Exit 0**: keep the fingerprint from the `plan:` line. Show the entry lines as they are, then the `logged + planned = total` line of each day: the entry lines carry the budget line and the final type, which the table did not have and which are sent to MyTime. Only the `DRY-RUN` lines stay out. Ask for the go-ahead, recommending yes and saying that an entry cannot be edited or deleted from here.
- **Exit 2**: nothing was written. Show the reasons, agree the change with the user, and run the dry run again. For `not assigned to you`, they pick another ticket or assign it to themselves in Jira. For a budget line reason, they set one in MyTime or pick another ticket. For `already submitted`, take that week out of the plan, as in step 2. For `could not check whether the week`, run the dry run again once, and stop if it says so again.

Only on a yes, run `adria mytime log "<plan>" --approved <fingerprint>` and report the `written` lines and the `read back:` totals.

- **Exit 2 or 3**: nothing was written. Show the reason. On 2, such as a plan that changed since the dry run, run the dry run again, show it and ask again: the earlier yes was for what it showed then. On 3, stop: `the week is locked` means that week takes no more entries.
- **Exit 4, or a call that was cut off**: some entries may exist. Show the whole output and ask the user to look at MyTime. Do not run that plan again: once they say what is there, build a new plan with only what is missing, and start this step over.

## 6. Submit, only when the user asked

They asked in their opening message or in answer to step 7. Take the week they named, else the oldest one that is full and not submitted. Run `adria mytime submit --week <monday> --dry-run`.

- **Exit 0**: show the week's total and, for each project, its hours and the team lead's name, or that it is already submitted. On `nothing to submit`, go to step 7. Otherwise ask whether to submit, recommending yes and saying plainly that a submitted week cannot be taken back. When a line contains `who received your week of <date>`, MyTime has no account for the team lead, so the CLI proposes whoever received the user's last week. Name that person and the reason in the question, and ask whether they are still the right one instead of recommending yes: only the user knows whether the lead has changed. On a no, the week is submitted in MyTime itself.
- **Exit 2**: nothing was submitted, for any project. Show the reason as it is. A day that is not at 8 h goes back to step 3. When the team lead cannot be established, say that this week has to be submitted in MyTime itself.

Only on a yes, run `adria mytime submit --week <monday> --approved <fingerprint>` and report the `submitted` lines. On `the week changed since the dry run`, do the dry run and ask again. On exit 4 or a call that was cut off, show the output, ask the user to look at MyTime, and submit nothing more.

## 7. Next

Say what was logged, which days are still short and why, and, in one line per week, whether it is submitted. Each fact appears once: leave out what step 5 or 6 reported in the same message. After a no in step 5, say that nothing was written and that the proposal is not kept. For a day short for want of a leave ticket's key, say again where to find the key (a colleague, last month's timesheet) and that the next run asks for it. When asked for something this skill cannot do (edit or delete an entry, take back a submission, overtime, travel expenses, recurring entries), say it is done in MyTime itself. Then propose the next step and stop, as a bulleted list with one `Recommended:` line when there are two options:

- `/adria-bt:mytime` fills the days still short, building the proposal again. Offer and recommend it while a gap remains that can be filled from here, leaving aside today when it is not over.
- Submitting the week, offered in plain words: they only have to ask for it. Offer it only for a week that is full and not submitted, and recommend it when no such gap remains.
- When neither of the others applies, the timesheet is in order and the next step is the work itself. With a ticket in `project.stages.doing`, offer `/adria-bt:implement <KEY>`, which goes on with it, with that real key written in. Offer `/adria-bt:start`, which picks the next ticket and creates its branch, only when none is in progress. If step 3 did not run, its `adria ticket mine` command tells you which.

Tell the user to start a command by typing it: a "yes" starts nothing.
