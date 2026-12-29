---
name: setup
description: Configure adria-bt once for this machine (Jira token, profile, roles, ticket language and detail). Use when asked to set up adria-bt, to renew the Jira token or to change the ticket language or detail, or when another adria-bt skill reports that adria-bt is not configured.
---

`adria setup` works out the account, the teams, the roles and the reachable projects on its own. This skill runs it, handles the token, and shows the user a draft before anything is written. It is done once and serves every project: the project, the epic and the title prefix belong to a feature, and `/adria-bt:spec` asks for them.

## Calling the CLI

- Run `adria <args>` from any folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead.
- Exit 0 is done. On any other exit, show the user the `error:` line (or the output when there is none) and stop: the same call gives the same result. Step 1 names the only errors that lead somewhere else.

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

The email candidates the CLI prints are the options: recommend the first, with its note in brackets as the reason. No question ever asks for a token or another secret. Speak in the user's terms, saying what a thing is for rather than what the report calls it: "your role: developer", not "manager: no".

## 1. Explore

Run `adria status`. When adria-bt is not configured yet, open with two lines on what comes: the Jira email and an API token if one is needed, then a draft to approve, with no configuration written before that. If a token is needed, add that storing it puts one rule in their Claude Code settings, so that the agent's file-reading tool cannot open the token file.

Then make sure the token works:

- `jira credentials: missing`: get the token, below.
- `jira credentials: stored for ...`: run `adria auth status`. `jira: OK, <name>` means the token works. On `Jira rejected the stored token (HTTP 401)`, get the token, below. Show any other error as it is and stop: a new token would not fix it.

Then go to step 2.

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

## 2. Show the draft

**Already configured** (`status: ready` in step 1). When the user has already said what they want, take that path directly. Otherwise summarise in at most four lines: account, role, ticket language and detail, and that the token works. Then ask which path to take, the first recommended:

- **Keep it**: go to step 4.
- **Change the ticket language or detail**: ask which value, unless they said, then carry on below with its `--set`.
- **Read my account again**, for a new team, role or project: carry on below.

**The dry run.** Run `adria setup --dry-run`, with each value the user chose as `--set language=fr|en|project` or `--set detail=full|light`. It prints `set:`, `kept:` and `warnings:` sections and ends on `setup complete`.

Show the draft as a list, one value per item:

- the account's name, and the role: once when it is the same in every project, else per project
- the projects the token reaches, saying that any of them can be used from now on
- the ticket language: French, English, or each project's own, which is the default
- the ticket detail: `full` (what, acceptance criteria, blocker links; the default) or `light` (title and a two-line description)
- "credentials protection on"; when it is under `set:` instead of `kept:`, show that line in full, because this write is what adds the rule
- the warnings, only if there are any

When something was already configured, show each value that changes as old and new. Say the configuration is stored under `~/.claude/adria-bt/`, outside every repository.

Then ask whether to write it, recommending it. The question names the account, the ticket language and the detail, and says that they can type another language or detail instead. A change becomes a `--set`: do the dry run again and come back here. The role comes from MyTime and has no `--set`. When they choose not to write it, say that the configuration is unchanged, and stop.

**A value that is not here.** When the user asks to change one of these, show what it becomes, ask, then run the command, which takes `--dry-run` too:

- What a project's statuses stand for: `adria project setup <KEY> --set "stage.<stage>=<status>"`, or `--fresh` to detect the project again. `none` as the status of `doing` or `review` means that tickets are never moved there. `adria project show <KEY>` gives the current values.
- Whether tickets can be created in a project: `adria project setup <KEY> --set create=never`, or `create=allowed` for a service desk, where adria creates none by default. Run `create=allowed` only when the user asks for it here in their own words, never because another command was refused. It never gives a permission that Jira refuses.
- A repository's commit or branch convention: `adria repo set "<folder>" --commit "<template>"` or `--branch "<template>"`.
- The project, the epic or the title prefix: nothing to store. `/adria-bt:spec` asks for them, feature by feature.

## 3. Write

Only once approved, run `adria setup` with the same `--set` list. It ends on `setup complete`.

## 4. Done

After a write, run `adria status` and end according to its `status:` line:

- Kept as it is in step 2, so no write: say nothing changed.
- `status: ready`: say setup is complete for every project on this machine, that the project and the epic are chosen in `/adria-bt:spec`, and that `/adria-bt:setup` can be run again at any time. When a warning says MyTime or the groups could not be read, add that running it again later brings the role up to date.
- `status: not ready`: say what is missing, from that line, and stop there.

In the first two cases, propose the next step and stop: a bulleted list, one option per item, any slash command in backticks, with a few words on what it does, then a blank line and one `Recommended:` line (`Recommandation :` in French) naming one and the reason in a few words. Tell the user to start it by typing the command: a "yes" starts nothing.

- `/adria-bt:challenge` puts an idea through hard questions before it becomes a spec and tickets. Recommend it when the user has something new to build.
- `/adria-bt:start` takes a ticket they already have, with its key after the command when they know it, and creates its branch. Recommend it when they came with a ticket. With no sign of either, leave the `Recommended:` line out.
