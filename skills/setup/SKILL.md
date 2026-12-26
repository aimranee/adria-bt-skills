---
name: setup
description: Configure adria-bt for a product folder (Jira token, profile, role, project, module, git conventions). Use when asked to set up adria-bt or configure this project, on first use in a new product folder, or when another adria-bt skill reports the folder is not configured.
---

`adria setup` works out nearly everything on its own. This skill runs it, handles the token, and brings the user only what is left: explore, present what you found, confirm with the user, then write.

## Calling the CLI

- Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead.
- Exit 0 is done. On any other exit, show the user the `error:` line (or the output when there is none) and stop: the same call gives the same result. Steps 1 and 2 name the only errors that lead somewhere else.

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

The candidates the CLI prints are the options: recommend the first, with its note in brackets as the reason. No question ever asks for a token or another secret. Add a one-line explainer only when the choice genuinely branches. Speak in the user's terms, saying what a thing is for rather than what the report calls it: "your history does not show how branches are named", not "no candidate"; "your role: developer", not "manager: no".

## 1. Explore

Run `adria status`. When the folder is not configured yet, open with two lines on what comes: the Jira email and an API token if one is needed, a few questions, then a draft to approve, with no configuration written before that. If a token is needed, add that storing it puts one rule in their Claude Code settings, so that the agent's file-reading tool cannot open the token file.

Then make sure the token works:

- `jira credentials: missing`: get the token, below.
- `jira credentials: stored for ...`: run `adria auth status`. `jira: OK, <name>` means the token works. On `Jira rejected the stored token (HTTP 401)`, get the token, below. Show any other error as it is and stop: a new token would not fix it.

Then, on `status: ready`, the folder is already configured: go to step 2. On anything else, do the dry run, below, then step 2.

### The token

The token reaches the CLI only through the clipboard; the chat never carries it.

1. Run `adria auth email` and ask its question. With one candidate, the second option is "Another address". With none, ask the user to type the email they sign in to Jira with, usually their work address. Jira refuses a good token sent with the wrong address, so settle this before the token.
2. Run `adria auth open jira`. Tell the user, in a few short lines, to sign in with that address on the page that opened (the command prints the page's address, for when no browser appears), and to create a token with the "Create API token" button, not "Create API token with scopes", which Jira refuses here. They copy it without pasting it here, not even as an answer, because it would stay in the conversation history. The clipboard is emptied once the token is stored, so they save it elsewhere first if they want to keep it. Then ask whether the token is copied, with "Done" and "I need help" as the options, and the page's address, the button's name and "do not paste it here" in the question.
3. On "Done", run `adria auth set jira --from-clipboard --email <email>`. Success prints `stored the Jira token for <name>`. Say in plain words what now protects the token, the rule in their Claude Code settings, then show the `credentials protection:` line in full, once. If it also prints `could not clear the clipboard`, ask the user to clear it.
4. Errors worth one more try. The last two clear the clipboard: have the user copy the token again, or create a new one if they closed the page, then go back to 3.
   - `the clipboard is empty` or `does not hold a single token`: tell the user to copy only the token, then ask as in 2.
   - `Jira refused the token`: say which address was used and ask whether it is the right one. If not, take the right one. If it is, first check which button made the token: one made "with scopes" is always refused here.
   - `Jira could not be reached or answered with an error`: the address and the token are not in question. Say so, and suggest waiting a few minutes first.

If the user pastes a token into the chat or into an answer, leave it unused and call it only "the token you pasted". Say plainly why: it is now in this conversation's history, so it counts as exposed. Have them revoke it on the same page, then create and copy a new one. Ask as in 2, and continue at 3.

### The dry run

Run `adria setup --dry-run` with every answer collected so far, each as `--set "key=value"`. The double quotes keep spaces and `{placeholders}` intact. Repeat every answer on every run: the CLI remembers a choice only once the project file validates. The output has `set:`, `kept:`, `warnings:` and `needs a choice:` sections. Labels such as `project <KEY>.stages.review`, `profile.roles.<KEY>` and `repos.<repo>.commit` name each value. It ends on `setup incomplete: N choice(s) left` or `setup complete`. While choices are left, missing project lines and a warning that nothing is saved are normal: leave them out of what you tell the user.

## 2. Present findings and ask

**Already configured.** When the user has already said what they want, a redo or a change, take that path directly. Otherwise summarise in at most four lines: project and module, epic, role, that the token works, and that the rest can be shown on request (the `adria status` output). Then ask which path to take, naming the project and module. The three below are the options, the first recommended.

- **Keep it**: go to step 5.
- **Change one value**: ask which, unless they said, turn it into a `--set` (step 3), do the dry run, ask any choice it lists, then step 3.
- **Go through all of it again**, which detects everything from scratch: tell the user in one line that nothing is written until they approve the draft, so stopping halfway keeps the old configuration. Then run `adria setup --fresh --dry-run` and carry on below as on a first setup. Keep `--fresh` on every run of this pass, the write in step 4 included, together with the `--set` list: without it, the write keeps the old values.

**Not configured yet, or going through it again.** Summarise the first dry run in a few lines: what was detected, what is missing, and how many questions there are. Count the ticket language too when nothing shows it yet (below), and say "about" while the project is unknown, because it can settle or add some.

Then ask the choices. Each is printed as `<key>: <question>`, followed by one `--set` line per candidate, and a `<PLACEHOLDER>` line when any value is accepted. Ask the first one listed. Between questions, say only how many are left, counting down from that number, with the reason in a few words if it moves otherwise: what was detected waits for the draft. The first time an epic or a title prefix comes up, in a question or in the draft, say what a module is: one part of the project, with its own epic and title prefix, named after the prefix. With no candidate:

- Going through it again on the same project: recommend the current value, from the `adria status` output of step 1, with its result, and say it is the current one. A value the user called wrong is the exception: ask what it should be, even when the dry run detects it again.
- A commit or branch convention: look at that repository's last ten subjects (`git -C "<folder>" log -10 --no-merges --format=%s`) or its branch names (`git -C "<folder>" branch -a`), offer two or three as the options, and ask which one shows the convention the team wants. With none to offer, ask the user to paste one real commit message or branch name from that repository. Derive the template from the answer, then ask whether to use it, with the template and its result in the question. They can also write the template: `{key}` is the ticket key, `{type}` the kind of work, such as feature or bugfix, `{sprint}` the sprint number, `{summary}` what the commit changes or, in a branch, the ticket's title. `{type}/{key}-{summary}` gives `feature/ABC-12-add-the-export-button`. A commit template needs `{key}`: when the message has no ticket key, ask where it goes.
- An epic or a title prefix: say what is needed, with one example: the prefix `Shop` gives `Shop: Add the export button`.

In the last two, leave the mark out: conventions differ, and a quick pick of an invented default would store the wrong one. Use the project's own key in examples once it is known.

Add the answer to the running `--set` list and do the dry run again before the next question: an answer can settle or change the choices after it, `project` most of all. When that run rejects the answer with an `error:` that quotes it, drop that `--set`, show the error and ask that choice again. When the dry run ends on `setup complete` and the language is known, go straight to the draft.

**Ticket detail and language** have defaults. Detail is `profile.detail`. Language is the one on the `profile:` line of `adria status`, else `project <KEY>.language`. When the project lines show neither, it is one more choice, counted and asked like the others: French or English, recommending the one the user is writing in.

## 3. Confirm and edit

Show the draft as a list, one value per item: project and module, epic, title prefix, stages, ticket language, ticket detail (`full`: what, acceptance criteria, blocker links; `light`: title and a two-line description), role, the commit and branch template of each repository, "credentials protection on", and the warnings only if there are any. Mark each value the user did not choose with where it comes from ("from your history"), since this is the first place they see it. On a redo, show each value that differs from what is stored as old and new: "now `{key}: {summary}` instead of `[{key}] {summary}`". When the protection is under `set:` instead of `kept:`, show that line in full: this write is what adds the rule. Say the configuration is stored under `~/.claude/adria-bt/`, outside every repository. Stages, ticket types, sprints and the project's language are shared by every folder of the Jira project. When one of them is under `set:` for a project that was already configured, say in one line that the change reaches those folders too.

Then ask whether to write it, recommending it, with the project and module in the question, which also says every time that they can type any line to change instead, and names any change that reaches the project's other folders. When they choose not to write it, say that the configuration is unchanged, and stop. Turn a change into a `--set` (`project`, `epic`, `prefix`, `stage.<stage>`, `commit[:<repo>]`, `branch[:<repo>]`, `language=fr|en`, `detail=full|light`), do the dry run again, and come back here through any new choice. The role comes from MyTime and the module takes its name from the title prefix; neither has a `--set`.

## 4. Write

Only once approved, run `adria setup` with the same `--set` list, and `--fresh` when the dry runs had it. It ends on `setup complete`; a new choice sends you back to step 2.

## 5. Done

After a write, run `adria status` and end according to its `status:` line:

- Kept as it is in step 2, so no write: say nothing changed.
- `status: ready`: say setup is complete, that challenging an idea and creating Jira tickets now use this configuration, and that `/adria-bt:setup` can be run again at any time to change it.
- `status: not ready`: say what is missing, from that line, and stop there. When a warning says MyTime or the groups could not be read, the user runs `/adria-bt:setup` again later to set the role.

In the first two cases, propose the next step and stop: a bulleted list, one option per item, any slash command in backticks, with a few words on what it does, then a blank line and one `Recommended:` line (`Recommandation :` in French) naming one and the reason in a few words.

- `/adria-bt:challenge` puts an idea through hard questions before it becomes a spec and tickets. Recommend it when the user has something new to build. Tell the user to start it by typing the command: a "yes" starts nothing.
- The list of their open tickets, offered in plain words: they only have to ask for it. Run `adria ticket mine` when they do.
