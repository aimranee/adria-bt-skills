# Writing local tickets

The approved breakdown goes into `tickets.md`, which `/adria-bt:start`, `/adria-bt:implement` and `/adria-bt:pr` read. Nothing is sent to Jira.

## The file

- **Tickets under one of these keys are already in a `tickets.md`** (step 2): edit that file. Its tickets that are `done` or started stay word for word with their numbers, the approved ones replace the other open ones under the keys split in this run, and new numbers follow the highest kept. Tickets under any other key are not touched.
- **None are**: write `.scratch/<feature>/tickets.md`, beside the spec when there is one, else in the folder that step 4 of `${CLAUDE_PLUGIN_ROOT}/skills/spec/SKILL.md` describes. When that file exists for other keys, propose another `<feature>` name: replacing it would lose its done marks.

The tickets are in the order they are to be built, blockers first. The bold labels, `open`, `done` and `none` stay in English whatever the language, because the skills read them:

```markdown
# <Feature name>: local tickets

## 1. <title>

- **Jira**: DEMO-12
- **Status**: open
- **Blocked by**: none

<what it delivers>

- [ ] <criterion>
- [ ] <criterion>

## 2. <title>

- **Jira**: DEMO-12
- **Status**: open
- **Blocked by**: 1
```

`Blocked by` holds the numbers of this file, or a Jira key for a ticket outside it, separated by commas. `/adria-bt:implement` adds a `Started at` line and sets `done`.

Then keep the file out of git as step 5 of the spec skill does for the spec.

## Next

Give the file's path, say that it stays on their machine and that Jira was not changed, and name in a line each what an existing ticket lacks and the user may want to add there. Then propose the next step and stop, telling the user to start it by typing the command: a "yes" starts nothing.

- `/adria-bt:start <KEY>` creates the branch that all the local tickets under that key share. Write in the real key of the first open ticket that nothing blocks. When that key's branch is already checked out, give `/adria-bt:implement <KEY>` instead.
