---
name: domain-modeling
description: Build and sharpen a project's domain model, in GLOSSARY.md and decision records (ADRs). Use whenever a business term is being defined, renamed, disputed or used in two senses, when writing or editing a GLOSSARY.md or an ADR, or when the user says "what do we call this", "add it to the glossary", "record this decision", "comment on appelle ça", "ajoute-le au glossaire" or "note cette décision".
---

# Domain modelling

Actively build and sharpen the project's domain model as you design. This is the *active* discipline: challenging terms, inventing edge-case scenarios, and writing the glossary and decisions down the moment they crystallise. (Merely *reading* `GLOSSARY.md` for vocabulary is not this skill: that's a one-line habit any skill can do. This skill is for when you're changing the model, not just consuming it.)

It needs no Jira and no setup. Speak to the user in the language they write in, French or English. Write in the language the existing glossary or records already use; when there are none, in the language of the repository's other documents.

## File structure

The glossary and the decision records live in each repository, next to the code they describe, so they are versioned and reviewed with it. The product folder that groups the repositories is often not a git repository itself: a file left there reaches nobody else.

```
<product folder>/
├── backend/
│   ├── GLOSSARY.md
│   ├── docs/
│   │   └── adr/
│   │       ├── 0001-event-sourced-orders.md
│   │       └── 0002-postgres-for-write-model.md
│   └── src/
└── frontend/
    ├── GLOSSARY.md
    └── src/
```

- **A term** goes in the repository the user named, else in every repository whose code uses it, with the same text in each: someone who opens only one of them has to find it. A term no code uses yet goes where that code will be. An entry held in several is changed in all of them, so they never disagree.
- **A decision** is recorded once, in the repository whose code carries it. When it binds several, that is the one that would change most if the decision were reversed.

If a `GLOSSARY-MAP.md` exists at a repository's root, that repository has several contexts, each with its own glossary: see [GLOSSARY-FORMAT.md](GLOSSARY-FORMAT.md). If the repository already keeps its glossary or its records in other files, use those files and their format. A glossary kept outside the repository, on a wiki page for instance, is never written to: say where it is and leave it.

Create files lazily: only when you have something to write. If no `GLOSSARY.md` exists, create one when the first term is resolved. If no `docs/adr/` exists, create it when the first ADR is needed.

## During the session

### Challenge against the glossary

When the user uses a term that conflicts with the existing language in `GLOSSARY.md`, call it out immediately. "The glossary says an invoice is 'closed' once it is paid. You just used it for one that is sent. Which one is it?"

### Sharpen fuzzy language

When the user uses vague or overloaded terms, propose a precise canonical term. "'Client' could be the company that pays or the person who signs in. Which one is it?"

### Discuss concrete scenarios

When domain relationships are being discussed, stress-test them with specific scenarios. Invent scenarios that probe edge cases and force the user to be precise about the boundaries between concepts.

### Cross-reference with code

When the user states how something works, check whether the code agrees. If you find a contradiction, surface it: "You said an invoice can be refunded in part, but the code only refunds the full amount. Which one is right?" Check the other repositories of the product too: the backend and the frontend often name one concept differently.

### Update GLOSSARY.md inline

When a term is resolved, update `GLOSSARY.md` right there. Don't batch these up: capture them as they happen. Use the format in [GLOSSARY-FORMAT.md](GLOSSARY-FORMAT.md), with three limits:

- An entry states only what the user said or accepted, or what the code shows. Leave out what you assumed or chose for them ("your call"), or hold the entry until they settle it.
- `_Avoid_` lists only words this conversation ruled out, never one the glossary defines or the user's own definition uses. With none, leave the line out.
- A term for something that does not exist yet is a proposal: settle it with the user before you write it.

`GLOSSARY.md` should be totally devoid of implementation details. Do not treat `GLOSSARY.md` as a spec, a scratch pad, or a repository for implementation decisions. It is a glossary and nothing else.

### Offer ADRs sparingly

Only offer to create an ADR when all three are true:

1. **Hard to reverse**: the cost of changing your mind later is meaningful
2. **Surprising without context**: a future reader will wonder "why did they do it this way?"
3. **The result of a real trade-off**: there were genuine alternatives and you picked one for specific reasons

If any of the three is missing, skip the ADR. Otherwise, write it once the user takes the offer. Use the format in [ADR-FORMAT.md](ADR-FORMAT.md).

## Next

When this skill was reached from another skill or in the middle of other work, name the files written in one line, then go back to that work. When the user asked for it directly, list the files written in each repository and say they are not committed: they go in on the branch of the ticket this work belongs to, not on the base branch. When no ticket was named, say that they stay where they are, uncommitted, until a ticket's branch takes them. Then propose the next step and stop: a bulleted list of the options that apply, any slash command in backticks, with a few words on what it does, then, when there are two, a blank line and one `Recommended:` line (`Recommandation :` in French) naming one and the reason in a few words.

- `/adria-bt:start <KEY>` creates the ticket's branch, and these files can go along with it. Offer it only when you know the ticket's key, written in the command, and its branch is not checked out.
- `/adria-bt:tickets` drafts the ticket for the work these terms came out of. Offer it when there is something to build and no ticket was named, and recommend it when what to build is settled.
- `/adria-bt:challenge` puts the idea behind these terms through hard questions. Offer it when there is something new to build, and recommend it when that idea is still open.

Tell the user to start it by typing the command: a "yes" starts nothing. When none of these applies, say that there is no command to run next, and stop.
