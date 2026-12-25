---
name: spec
description: Turn the current conversation into a local spec in .scratch/<feature>/spec.md, by synthesis rather than interview.
disable-model-invocation: true
---

Take the conversation and what you know of the code, and write a spec. This is synthesis: write down what the conversation already settled. When it left open a decision the spec cannot do without, name that decision to the user and suggest `/adria-bt:challenge` rather than choosing for them.

## 1. Explore

Explore the repositories to learn the current state of the code, if you have not already. Use the vocabulary of the code and of any glossary throughout the spec, and respect the decision records in the area you touch.

## 2. Sketch the test seams

Sketch the seams at which the feature will be tested. Prefer existing seams to new ones, and the highest seam possible. When new seams are needed, propose them at the highest point you can. The fewer seams across the codebase the better; the ideal number is one.

Check with the user that this matches what they expect, saying in plain terms where the tests will call the feature. It is the one question this skill asks.

## 3. Write the spec

The file is `.scratch/<feature>/spec.md` in the product folder: the working folder when it holds the product's repositories, or its parent when the working folder is one of several sibling repositories. `<feature>` is a short kebab-case name. When the file already exists, show its first lines and ask whether to replace it or use another name.

Write in the language of the conversation, with this template:

<spec-template>

# <Feature name>

## Problem Statement

The problem the user is facing, from the user's perspective.

## Solution

The solution to the problem, from the user's perspective.

## User Stories

A numbered list, one story per distinct capability a user gains, each in the format:

1. As a <actor>, I want <feature>, so that <benefit>

<user-story-example>
1. As a mobile bank customer, I want to see the balance of my accounts, so that I can make better informed decisions about my spending
</user-story-example>

The list covers every capability of the feature. A format or implementation decision ("the date is written as an ISO date") is not a story: it belongs under Implementation Decisions.

## Implementation Decisions

The implementation decisions that were made. These can include:

- The modules that will be built or changed
- The interfaces of those modules that will change
- Technical clarifications from the developer
- Architectural decisions
- Schema changes
- API contracts
- Specific interactions

Leave out file paths and code snippets: they go stale quickly.

## Open Questions

The decisions the conversation did not settle that change what a user sees or can do, or that are costly to reverse, each with what depends on it. Put them here rather than settling them above. Anything else, such as the path of a route, is left to whoever builds it and not listed. Omit the section when there are none.

## Testing Decisions

The testing decisions that were made:

- What makes a good test here: external behaviour only, not implementation details
- The seams from step 2, and the modules tested through them
- Prior art: similar tests already in the codebase

## Out of Scope

What this spec does not cover.

</spec-template>

## 4. Keep it local

The spec stays on this machine: it is never committed, pushed or sent to Jira. Mention git to the user only when you changed something or they have something to do.

When the folder holding `.scratch` is itself a git repository (it has its own `.git`), make sure git ignores the spec. Run these there:

1. `git ls-files --error-unmatch .scratch/<feature>/spec.md`. Exit 0 means the spec is already tracked, and no ignore rule can change that: tell the user, suggest `git rm --cached` on it, and change nothing yourself.
2. Otherwise `git check-ignore -q .scratch/<feature>/spec.md`. Exit 0: already ignored, nothing to do.
3. Exit 1: git would track it. Get the local exclude file's path from `git rev-parse --git-path info/exclude` (a file that is never committed). Read it. When no line is exactly `.scratch/`, add that line at the end, on a line of its own, with the Edit tool; when the file does not exist, create it holding that one line. Leave every existing line as it is. Tell the user in one line.

When that folder has no `.git` of its own, change no exclude file, even if a repository further up contains it.

## 5. Next

Give the user the spec's path, say that it stays on their machine, and name its open questions if it has any, one short line each, since the file holds the detail. Then propose the next step and stop: a bulleted list, one option per item, any slash command in backticks, with a few words on what it does.

- `/adria-bt:tickets` splits the spec into Jira tickets.
- `/adria-bt:challenge` settles the open questions first. Offer it only when there are some, then leave a blank line and add one `Recommended:` line (`Recommandation :` in French) with the reason in a few words: this one when a question would change how the work is split, `/adria-bt:tickets` otherwise.

Tell the user to start it by typing the command: a "yes" starts nothing.
