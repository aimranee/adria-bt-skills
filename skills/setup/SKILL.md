---
name: setup
description: Configure adria-bt for a product folder (Jira token, profile, role, project, module, git conventions). Use when asked to set up adria-bt or configure this project, on first use in a new product folder, or when another adria-bt skill reports the folder is not configured.
---

`adria setup` works out nearly everything on its own. This skill runs it, handles the token, and brings the user only the choices the CLI prints. The user's whole part: copy a token once, answer those choices, approve the summary.

## Calling the CLI

- Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead.
- Exit 0 is done. On any other exit, show the user the `error:` line (or the output when there is none) and stop: the same call gives the same result. Steps 1, 2 and 4 name the only errors that lead somewhere else.

## 1. Read the state

Run `adria status`.

- `jira credentials: missing`: go to step 2.
- `jira credentials: stored for ...`: run `adria auth status`. `jira: OK, <name>` means the token works; otherwise go to step 2.
- `status: ready` with a working token: the folder is already configured. Show the project lines and ask whether the user wants to change anything. Nothing to change: stop. A change: carry it as a `--set` (step 4) into step 3.
- Anything else: step 3.

## 2. The token

The token reaches the CLI only through the clipboard; the chat never carries it.

1. Run `adria auth open jira`. Tell the user, in one or two lines, to create an API token on the page that opened (the command prints its address, for when no browser appears), copy it, and reply "done".
2. On "done", run `adria auth set jira --from-clipboard`. Success prints `stored the Jira token for <name>`. Tell the user it also added a rule to their Claude Code settings that stops the agent's file-reading tool from opening the token file, and show the settings line it printed. If it also prints `could not clear the clipboard`, ask the user to clear it.
3. Errors the user can fix, each worth one more try:
   - `the clipboard is empty` or `does not hold a single token`: ask the user to copy only the token, then reply "done".
   - `no email known for the account`: ask for their Atlassian account email and re-run with `--email <email>`.
   - `Jira refused the token`: the CLI has cleared the clipboard. Ask the user to copy the token again from the page, or to create a new one if they closed it. Refused a second time, the email may be the wrong one: ask for their Atlassian account email and re-run with `--email <email>`.

If the user pastes a token into the chat, leave it unused and refer to it only as "the token you pasted". Tell them to revoke it on the same page, create a new one, copy it and reply "done", then continue at 2.2.

## 3. Dry run

Run `adria setup --dry-run` with every answer collected so far, each as `--set "key=value"`. The double quotes keep spaces and `{placeholders}` intact. Repeat every answer on every run: the CLI remembers a choice only once the project file validates.

The output has `set:`, `kept:`, `warnings:` and `needs a choice:` sections. Labels such as `project <KEY>.stages.review`, `profile.roles.<KEY>` and `repos.<repo>.commit` name each value. The last line decides the next step:

- `setup incomplete: N choice(s) left`: step 4.
- `setup complete`: step 5.

## 4. Ask the choices

Each choice is printed as `<key>: <question>`, followed by one `--set` line per candidate, with a note in brackets, and a `<PLACEHOLDER>` line when any value is accepted.

- When a `project` choice is listed, ask only that one: its answer changes the other choices' candidates.
- Otherwise ask every listed choice, in one AskUserQuestion call when each has 2 to 4 candidates. Put the first candidate first, marked recommended, with its note as the description; the user types any other value through "Other".
- With one candidate or none, ask in one line: the candidate as the recommendation, or what kind of value is needed (an epic key, a title prefix, a template using `{key}`, `{type}`, `{sprint}`, `{summary}`).

Add each answer to the running `--set` list and go back to step 3. When the next run rejects an answer with an `error:` that quotes it, drop that `--set`, show the error and ask that choice again.

## 5. Approve and write

Show the summary, one line each: project and module, epic, title prefix, stages, ticket language, role, the commit and branch template of each repository, the credentials protection line, and every warning.

Then ask one AskUserQuestion call with three questions:

- **Ticket language**: French or English. Recommend `profile.language`, else `project <KEY>.language`; with neither, recommend none.
- **Ticket detail**: `full` (what, acceptance criteria, blocker links) or `light` (title and a two-line description). Recommend `profile.detail`.
- **Write this configuration?**: "Yes" (recommended) or "Change something".

"Change something": ask what, turn it into a `--set` (`project`, `epic`, `prefix`, `stage.<stage>`, `commit[:<repo>]`, `branch[:<repo>]`) and go back to step 3. The role comes from MyTime and the module takes its name from the title prefix; neither has a `--set`.

"Yes": run `adria setup` with the same `--set` list, adding `--set language=fr|en` or `--set detail=full|light` only for a preference the user changed. It ends on `setup complete`; a new choice sends you to step 4.

## 6. Finish

Run `adria status` and show it. End with one line:

- `status: ready`: the folder is configured; `adria ticket mine` lists the user's open tickets.
- `status: not ready`: what is missing, from that line. When a warning says MyTime or the groups could not be read, the user runs `/adria-bt:setup` again later to set the role.
