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

Ask one question at a time, in the user's language, with the AskUserQuestion tool. Look the answer up first, then offer what you found:

- **Options**: at most three, each naming its outcome ("Start DEMO-14", not "Yes"). The recommended one comes first, with `(Recommended)` (`(Recommandé)` in French) at the end of its label and the reason in its description. With no basis for a recommendation, leave the mark out.
- **The user's own answer**: the tool adds that row itself, so never add one.
- **A single proposal**: the second option is what happens without it, such as "Leave this day out".
- **More than three candidates**: offer the best three, list the others above, and say in the question that they can be typed.
- **Nothing to propose**: ask in plain text.
- **What the question says**: the user may see nothing else while it is open, so it names what is decided: the ticket, the day, the person.
- **Approving a write**: show in full what will be written, then ask, with its count or target in the question. The first option is the write in plain words ("Write 8 entries"), the second is not doing it. Only the first option, or an explicit yes, goes on. Any other typed text is a change to make or a new question: deal with it, show the result, then ask again. A change is never an approval.

If the tool is not available, ask in plain text with numbered options.

## 1. Read the context

Run `adria context --json`. When `ready` is false, show the user each entry of `missing`, suggest `/adria-bt:setup`, and stop. The steps below use `user.name` and `ticket.language`.

## 2. Read the weeks

Run `adria mytime week --json`: this week and the one before. For an older period, add `--weeks <N>` or `--until <YYYY-MM-DD>`. The `gaps` are the days to fill: keep them for step 3, which lists them once with what was found. Write dates for the user as `Tue 17 Nov` (`mar. 17 nov.` in French), except in CLI lines shown as they are. Say now only what applies:

- **A day over 8 h, or a gap that is not a whole number of hours**: it can only be put right in MyTime, and the week cannot be submitted before it is.
- **A gap in a week where a project is `submitted: true`**: leave that week out of the plan, and say it can only be completed in MyTime itself.
- **`submitted: null`**: the state is unknown, so show `problem` and never call it "not submitted".

When the user named a week to submit, only that week's gaps are filled. Mention the gaps of other weeks in one line and leave them: they do not stop step 6.

No gap left to fill: say so, with one line per week, submitted or not, naming the project only when the week has several. Go to step 6 when the user asked to submit, else to step 7.

## 3. Find what the days were spent on

Look before asking. A day the user has already explained, such as "I was on leave", skips the commit search and the working-days question below.

1. **Commits.** In each repository (the product folder itself or its immediate sub-folders), take the email from `git -C "<folder>" config user.email`, then run `git -C "<folder>" log --all --author="<email>" --since="<first gap> 00:00" --until="<last gap> 23:59" --date=short --format="%ad %S %s"`. The ticket key is in the subject or in the branch (`%S`). No commit at all: try the user's name, in case they commit under another address.
2. **Entries already logged** on the days around the gap, in the output of step 2.
3. **Tickets in progress**: `adria ticket mine --json`, which covers all the user's projects, as a timesheet does. Keep those whose `stage` is `doing`, `review` or `under way`.

Run `adria ticket get <KEY>` on each ticket you plan to use, except a stored leave ticket. MyTime entries are refused on a ticket whose assignee is not the user. For a sub-task, use its parent Story when that one is the user's.

Show one list, a line per day to fill: the date, the hours missing, the holiday if any, then the tickets found and what points to them, or "nothing found". Today is on it even when the day is not over; say so. Only then ask what no evidence shows: "Were all of these ordinary working days, with no leave, sick day or travel?", with the dates. The options are "All working days", recommended, naming the public holiday as the exception when there is one, and "Some were not": then ask which days and what they were. When a gap has a holiday marked `(estimated)`, ask next whether that day really was the holiday.

**Leave tickets.** Leave and travel go on shared tickets, stored by kind, and a public holiday needs its 8 hours too. Take the kind from the user's words: `holiday` (public holiday, jour férié), `vacation` (annual leave, congé, vacances), `sick` (maladie, arrêt), `travel` (déplacement, mission) or `parental` (paternité, maternité). Days off that the user calls "holiday" in English are `vacation`. Within a vacation, a day the week view marks as a public holiday goes on the `holiday` ticket. Any other leave (bereavement, a medical visit, training) has no kind: leave that day out and say it must be logged in MyTime itself.

Run `adria mytime leave` to see the stored tickets. When a kind you need is `not set`, run `adria mytime leave --find <kind>` before asking anything:

- **One candidate**: ask whether to use it, recommending it, with its key and title in the question. The second option is "Leave that day out". The search goes by title and can miss a ticket, and an entry on the wrong one cannot be edited or deleted from here, so the user confirms it even when it is alone.
- **Several**: ask which one, giving each option's key and title. Recommend one only for a reason you can give: step 2 shows entries of type `HORS_PRODUCTION` or `DEPLACEMENT` on it, or else it comes first and is the only one under an epic. Without such a reason, ask with no recommendation: travel tickets, for one, often differ by client or country.
- **`only the first 100 matches were read`**: say in the question that there may be other tickets, and recommend none, even when one candidate is shown.
- **None found, or the search fails**: name that kind alone and ask for its key without a recommendation, since you cannot know it: a colleague or last month's timesheet has it. Offer the tickets of any `HORS_PRODUCTION` or `DEPLACEMENT` entries of step 2 as a hint, two at most, then "Leave that day out"; with no such ticket, ask in plain text. Say in the question itself that without the key that day is left out and the other days go on, so the user knows that not having it is a fine answer.

Store the key with `adria mytime leave <kind>=<KEY>` and show the title it prints, so a wrong key is noticed. If the user does not have the key, leave those days out and go on.

## 4. Propose the entries

Show one table: day, ticket and title, hours, office or remote, description. The rules it follows:

- Each day ends at exactly 8 h, counting what is already logged, in whole hours.
- An entry already logged cannot grow: the missing hours of that day go on another ticket.
- Few tickets, two to five in a week, rather than a scatter.
- The description is one line in `ticket.language`, else the `language` of the ticket's project, else the language the user writes in, saying what was done, drawn from the commits.
- Office or remote follows what the user's logged entries show. With nothing to follow, write office.
- **To confirm** marks each row that rests on no direct evidence: a day filled from the days around it, a place you assumed, today when it is not over and the user did not give its hours.

When the user's message gave the day, the tickets and the hours, and no row is to confirm, show neither the list of step 3 nor this table: go straight to step 5, which shows the entries and asks before writing. Otherwise ask one question: are these entries right? It gives the number of entries, the total hours and each row to confirm. The options are "They are right", recommended, which also accepts the rows to confirm, and "Change something". Apply any change, show only the days that changed, and ask again.

## 5. Dry run, then write

Write the plan as UTF-8 JSON to `adria-mytime-<first date>.json` in a temporary folder, outside every repository:

```json
{"entries": [{"date": "YYYY-MM-DD", "ticket": "DEMO-5", "hours": 8, "description": "<one line>", "type": "NORMAL"}]}
```

`type` is `NORMAL` for the office and `REMOTE` for remote work. On a stored leave ticket the CLI sets the type itself.

Run `adria mytime log "<plan>" --dry-run`.

- **Exit 0**: keep the fingerprint from the `plan:` line. Show the entry lines as they are, then the `logged + planned = total` line of each day: the entry lines carry the budget line and the final type, which the table did not have and which are sent to MyTime. Only the `DRY-RUN` lines stay out. When a description rests on no commit and no word of the user, say so under the lines, with what you drew it from, so the approval covers it. Ask whether to write them, recommending it. The question gives the number of entries and the total hours, and says that an entry cannot be edited or deleted from here.
- **Exit 2**: nothing was written. Show the reasons, agree the change with the user, and run the dry run again. For `not assigned to you`, they pick another ticket or assign it to themselves in Jira. When the reason names several budget lines and says to name one of them, ask which of the open ones, recommending one only for a reason you can state, and saying so when a closed one may be the ticket's default. Then add `"budgetLine": "<its exact name>"` to every entry of that project refused for it. When the reason says to log the entry in MyTime itself, take that entry out of the plan and tell the user it is theirs to log there. For any other budget line reason, they set one in MyTime or pick another ticket. For `already submitted`, take that week out of the plan, as in step 2. For `could not check whether the week`, run the dry run again once, and stop if it says so again.

Only once approved, run `adria mytime log "<plan>" --approved <fingerprint>` and report the `written` lines and the `read back:` totals.

- **Exit 2 or 3**: nothing was written. Show the reason. On 2, such as a plan that changed since the dry run, run the dry run again, show it and ask again: the earlier approval was for what it showed then. On 3, stop: `the week is locked` means that week takes no more entries.
- **Exit 4, or a call that was cut off**: some entries may exist. Show the whole output and ask the user to look at MyTime. Do not run that plan again: once they say what is there, build a new plan with only what is missing, and start this step over.

## 6. Submit, only when the user asked

They asked in their opening message or in answer to step 7. Take the week they named, else the oldest one that is full and not submitted. Run `adria mytime submit --week <monday> --dry-run`.

- **Exit 0**: show the week's total and, for each project, its hours and the team lead's name, or that it is already submitted. On `nothing to submit`, go to step 7. Otherwise ask whether to submit, recommending it. The question gives the week, its total and the name of each person who receives it, and says plainly that a submitted week cannot be taken back. When a line contains `who received your week of <date>`, MyTime has no account for the team lead, so the CLI proposes whoever received the user's last week. Give that reason in the question too, ask whether that person is still the right one, and recommend neither option: only the user knows whether the lead has changed. The options are "Submit to <name>" and "Do not submit": on the second, the week is submitted in MyTime itself.
- **Exit 2**: nothing was submitted, for any project. Show the reason as it is. A day that is not at 8 h goes back to step 3. When the team lead cannot be established, say that this week has to be submitted in MyTime itself.

Only once approved, run `adria mytime submit --week <monday> --approved <fingerprint>` and report the `submitted` lines. On `the week changed since the dry run`, do the dry run and ask again. On exit 4 or a call that was cut off, show the output, ask the user to look at MyTime, and submit nothing more.

## 7. Next

Say what was logged, which days are still short and why, and, in one line per week, whether it is submitted. Each fact appears once: leave out what step 5 or 6 reported in the same message. When the user declined in step 5, say that nothing was written and that the proposal is not kept. For a day short for want of a leave ticket's key, say again where to find the key (a colleague, last month's timesheet) and that the next run asks for it. When asked for something this skill cannot do (edit or delete an entry, take back a submission, overtime, travel expenses, recurring entries), say it is done in MyTime itself. Then propose the next step and stop, as a bulleted list with one `Recommended:` line (`Recommandation :` in French) when there are two options:

- `/adria-bt:mytime` fills the days still short, building the proposal again. Offer and recommend it while a gap remains that can be filled from here, leaving aside today when it is not over.
- Submitting the week, offered in plain words: they only have to ask for it. Offer it only for a week that is full and not submitted, and recommend it when no such gap remains.
- When neither of the others applies, the timesheet is in order and the next step is the work itself. With a ticket in `doing` or `under way`, offer `/adria-bt:implement <KEY>`, which goes on with it, with that real key written in. Offer `/adria-bt:start`, which picks the next ticket and creates its branch, only when none is in progress. If step 3 did not run, its command for the tickets in progress tells you which.

Tell the user to start a command by typing it: a "yes" starts nothing.
