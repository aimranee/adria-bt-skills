---
name: to-tickets
description: Split a spec or the current conversation into Jira tickets for this folder's module, and create them through the adria CLI once the user approves.
disable-model-invocation: true
---

Break a spec, plan or conversation into **tickets**: tracer-bullet vertical slices, each naming the tickets that **block** it. You draft, show and ask; `adria ticket create` is the only thing that writes to Jira.

## Calling the CLI

Run `adria <args>` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" <args>` instead.

## 1. Read the context

Run `adria context --json`. When `ready` is false, show the user each entry of `missing`, suggest `/adria-bt:setup`, and stop.

The steps below use `site`, `module.name`, `module.titlePrefix`, `module.epic`, `project.key`, `project.ticketTypes`, `project.sprints`, `ticket.language`, `ticket.detail` and `repos`.

## 2. Gather the source

Work from what the conversation already holds. When the user passes an argument, read it in full: a spec path with the Read tool, a ticket key with `adria ticket get <KEY>`. With neither and nothing in the conversation, look for `.scratch/*/spec.md` in the product folder and confirm with the user which one to use. None found: suggest `/adria-bt:challenge`, then `/adria-bt:to-spec`, and stop.

## 3. Explore the code

If you have not explored the repositories in `repos`, do so to learn the current state of the code. Titles and descriptions use the vocabulary of the code and of any glossary, and respect the decision records in the area you touch.

Look for prefactoring that makes the work easier: "make the change easy, then make the easy change".

## 4. Draft vertical slices

<vertical-slice-rules>

- Each slice cuts a narrow but COMPLETE path through every layer (schema, API, UI, tests): vertical, NOT a horizontal slice of one layer
- A slice may span several repositories, the backend and the frontend together: it is one user-visible change
- A completed slice is demoable or verifiable on its own
- Each slice is sized to fit in a single fresh context window
- Any prefactoring comes first

</vertical-slice-rules>

Give each ticket its **blocking edges**: the tickets that must be done before it can start, either others in this breakdown or existing Jira keys. A ticket with no blockers can start immediately.

**Wide refactors are the exception to vertical slicing.** A **wide refactor** is one mechanical change (rename a column, retype a shared symbol) whose **blast radius** fans across the whole codebase, so a single edit breaks thousands of call sites at once and no vertical slice can land green. Sequence it as **expand–contract**. First expand: add the new form beside the old so nothing breaks. Then migrate the call sites in batches sized by blast radius (per package, per directory), each batch its own ticket blocked by the expand, keeping CI green batch to batch because the old form still exists. Finally contract: delete the old form once no caller remains, in a ticket blocked by every migrate batch. When even the batches cannot stay green alone, keep the sequence but let them share an integration branch that all block a final integrate-and-verify ticket; green is promised only there.

For each ticket:

- **Type**: `Story` for a feature, `Bug` for a defect, taken from `project.ticketTypes`. When the type you need is not in that list, ask the user which listed type to use.
- **Summary**: short, starting with a capital, in `ticket.language`, and without the title prefix: the CLI adds `<titlePrefix>: ` itself.

## 5. Quiz the user

Present the breakdown as a numbered list, in `ticket.language`. For each ticket, show:

- **Title**: as Jira will show it, `<titlePrefix>: <summary>`
- **Type**
- **Blocked by**: the numbers or Jira keys that must be done first, or none
- **What it delivers**: the end-to-end behaviour this ticket makes work

Ask the user:

- Does the granularity feel right (too coarse, too fine)?
- Are the blocking edges right: does each ticket depend only on tickets that genuinely gate it?
- Should any tickets be merged or split further?

Iterate until the user approves the breakdown. That approval settles the content; the go-ahead to create comes in step 8.

## 6. Write the plan

**Sprint.** When `project.sprints` is true, run `adria sprint active <project.key>`. It prints `<name> (<id>)`: put the id in the plan as `"sprint": <id>` and keep the name for step 8. When it is refused with `expected one active sprint, found ...`, show the sprints it lists and ask the user which one; `"none"` keeps the tickets out of every sprint. When `project.sprints` is false, leave `sprint` out.

**File.** Write the plan as UTF-8 JSON to `adria-plan-<feature>.json` in the system temp folder, the one printed by `python -c "import tempfile; print(tempfile.gettempdir())"`, never in a repository:

```json
{
  "module": "<module.name>",
  "sprint": <id>,
  "tickets": [
    {"ref": "t1", "type": "Story", "summary": "<summary>", "description": "<markdown>", "blockedBy": []},
    {"ref": "t2", "type": "Story", "summary": "<summary>", "description": "<markdown>", "blockedBy": ["t1"]}
  ]
}
```

`ref` is your own label, used only in `blockedBy`; an existing ticket is named there by its Jira key. The CLI creates the `Blocks` links, so descriptions do not list blockers.

**Description**, in `ticket.language`, following `ticket.detail`:

- `full`: the end-to-end behaviour from the user's side, then a checkbox list of acceptance criteria. In French the headings are `## Quoi` and `## Critères d'acceptation`.

  ```
  ## What
  <what this ticket makes work, from the user's side, not a list of layers>

  ## Acceptance criteria
  - [ ] <criterion>
  - [ ] <criterion>
  ```

- `light`: two lines, what and why, with a blank line between them (lines without one join into a single paragraph).

The CLI converts this markdown for Jira and knows only `#` headings, paragraphs, `- ` bullets, `- [ ]` checkboxes, `` `code` `` and `**bold**`. Leave out file paths and code snippets: they go stale quickly.

## 7. Dry run

Run `adria ticket create "<plan>" --dry-run`.

- **Exit 0**: a `sprint: <name> (<id>)` or `sprint: none` line, one `would create <ref>: <title>` line per ticket, the exact requests as `DRY-RUN POST` lines, then `dry run OK, nothing written`. Go to step 8.
- **Exit 2**: a rule was broken and nothing was sent; the reasons are the indented lines after `REFUSED, nothing written:`. Fix the plan and run the dry run again. A refusal is a rule doing its job, so the fix keeps both the rule's intent and what the user approved:
  - A repeated prefix or a misspelt `ref`: fix it in the plan and tell the user in one line.
  - A title that is too long or an empty description: you are writing text the user has not seen. Fix it in the plan, then show the new title or the full new description, and carry it into step 8.
  - A refused type, a blocker that is an epic, `the blockedBy links form a cycle`: the breakdown itself has to change. Show the reason and the change you propose, and apply it only once the user agrees.
  - `expected one active sprint`: ask the user as in step 6.
  - A reason about the module or the epic (`is configured in`, `is not configured in`, `is not an epic of`): the folder's configuration is wrong. Show the reason, suggest `/adria-bt:setup`, and stop.

  Never change the plan just to get past a refusal: switching a refused type for another, or dropping a blocker the user wanted, needs the user's agreement first.
- **Exit 1 or 3**: show the `error:` line, or the output when there is none. When it names a Jira key from a `blockedBy`, ask the user for the right key and run the dry run again; otherwise stop.

## 8. Ask for the go-ahead

Show the titles from the `would create` lines, and in full every title or description you changed since the user approved the breakdown. Then ask one question carrying the count, the epic (`module.epic`) and the sprint (the name on the dry run's `sprint:` line, or "no sprint"):

> Create these N tickets under <epic>, in <sprint>, assigned to you? (yes/no)

Only an explicit yes goes on. Anything else creates nothing: a requested change goes back to the step it concerns, then through the dry run and this question again. The real call reads the same plan file the dry run passed, unchanged.

## 9. Create

Run `adria ticket create "<plan>"`. It prints one `created <KEY>: <title>` line per ticket, then `created: <keys>`. Report each ticket as `<KEY>: <title>` with its link, `<site>/browse/<KEY>`, `<site>` being `site` from step 1.

- **Exit 2**: refused, nothing was sent. Show the reasons and go back to step 7.
- **Exit 3** with an `error:` line: nothing was written. Show the line and stop.
- **Exit 4**: something was sent. The output starts with `PARTIAL, some changes were written:`, lists every ticket and link that exists, marks any request whose result is unknown as `sent, outcome unknown`, then gives `then it failed: <reason>`. Report what exists, with links, what is unknown, and the reason.
- **Anything else**, a crash included: treat the result as unknown.

After exit 4 or an unknown result, run `adria ticket create` no more in this conversation: a second run would create the tickets twice. `adria ticket mine` shows what exists; ask the user how to finish the rest by hand in Jira.
