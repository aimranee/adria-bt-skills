---
name: domain-modeling
description: Build and sharpen a project's domain model, in GLOSSARY.md and decision records (ADRs). Use whenever a business term is being defined, renamed, disputed or used in two senses, when writing or editing a GLOSSARY.md or an ADR, or when the user says "what do we call this", "add it to the glossary", "record this decision", "comment on appelle ça", "ajoute-le au glossaire" or "note cette décision".
---

# Domain modelling

Actively build and sharpen the project's domain model as you design. This is the *active* discipline: challenging terms, inventing edge-case scenarios, and writing the glossary and decisions down the moment they crystallise. (Merely *reading* `GLOSSARY.md` for vocabulary is not this skill: that's a one-line habit any skill can do. This skill is for when you're changing the model, not just consuming it.)

It needs no Jira and no setup. Speak to the user in the language they write in, French or English. Write in the language the existing glossary or records already use; when there are none, in the language of the repository's other documents.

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

When a term raises several questions, ask the one the others depend on and keep the rest for later. Put the scenario that tests a meaning inside the question that settles it, since a turn of its own only delays the answer, and ask a further question only when the user's own words leave something open. When two meanings compete, both are options, the likelier one recommended.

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

- **A term** goes in the repository the user named, else the one whose code uses it. When another repository uses it too, say which and ask whether to write the same entry there, recommending it. Ask this last, once what the entry holds is settled, so that each file is written once: someone who opens only one of them has to find it. An entry held in several is changed in all of them, so they never disagree.
- **A decision** is recorded once, in the repository whose code carries it. When it binds several, ask the user which, recommending the one that would change most if the decision were reversed.

If a `GLOSSARY-MAP.md` exists at a repository's root, that repository has several contexts, each with its own glossary: see [GLOSSARY-FORMAT.md](GLOSSARY-FORMAT.md). If the repository already keeps its glossary or its records somewhere else, use that place and its format.

Create files lazily: only when you have something to write. If no `GLOSSARY.md` exists, create one when the first term is resolved. If no `docs/adr/` exists, create it when the first ADR is needed.

## During the session

### Challenge against the glossary

When the user uses a term that conflicts with the existing language in `GLOSSARY.md`, call it out immediately. "The glossary says an invoice is 'closed' once it is paid. You just used it for one that is sent. Which one is it?", with "Paid" and "Sent" as the options.

### Sharpen fuzzy language

When the user uses vague or overloaded terms, propose a precise canonical term. "'Client' could be the company that pays or the person who signs in. Which one is it?"

### Discuss concrete scenarios

When domain relationships are being discussed, stress-test them with specific scenarios. Invent scenarios that probe edge cases and force the user to be precise about the boundaries between concepts.

### Cross-reference with code

When the user states how something works, check whether the code agrees. If you find a contradiction, surface it: "You said an invoice can be refunded in part, but the code only refunds the full amount. Which one is right?" Check the other repositories of the product too: the backend and the frontend often name one concept differently.

### Update GLOSSARY.md inline

When a term is resolved, show the entry whole, exactly as it will be written, with the file it goes in, and ask whether to write it, with the term and the file in the question. For a new file, that includes its heading and its opening sentence. Write only what was shown, once approved. Don't batch these up: capture them as they happen. Use the format in [GLOSSARY-FORMAT.md](GLOSSARY-FORMAT.md), with two limits:

- `_Avoid_` lists only words this conversation ruled out, never one the user's own definition uses. With none, leave the line out.
- A term for something that does not exist yet is a proposal of its own: ask about it separately, before you show the entry to write.

`GLOSSARY.md` should be totally devoid of implementation details. Do not treat `GLOSSARY.md` as a spec, a scratch pad, or a repository for implementation decisions. It is a glossary and nothing else.

### Offer ADRs sparingly

Only offer to create an ADR when all three are true:

1. **Hard to reverse**: the cost of changing your mind later is meaningful
2. **Surprising without context**: a future reader will wonder "why did they do it this way?"
3. **The result of a real trade-off**: there were genuine alternatives and you picked one for specific reasons

If any of the three is missing, skip the ADR. Show the record whole, offer it in one question naming the decision and the repository, and write it once approved. Use the format in [ADR-FORMAT.md](ADR-FORMAT.md).

## Next

When this skill was reached from another skill or in the middle of other work, go back to that work. When the user asked for it directly, list the files written in each repository and say they are not committed: they go in on the branch of the ticket this work belongs to, not on the base branch. When no ticket was named, say that they stay where they are, uncommitted, until a ticket's branch takes them. Then propose the next step and stop: a bulleted list of the options that apply, any slash command in backticks, with a few words on what it does, then, when there are two, a blank line and one `Recommended:` line (`Recommandation :` in French) naming one and the reason in a few words.

- `/adria-bt:start <KEY>` creates the ticket's branch, and these files can go along with it. Offer it only when you know the ticket's key, written in the command, and its branch is not checked out.
- `/adria-bt:tickets` drafts the ticket for the work these terms came out of. Offer it when there is something to build and no ticket was named, and recommend it when what to build is settled.
- `/adria-bt:challenge` puts the idea behind these terms through hard questions. Offer it when there is something new to build, and recommend it when that idea is still open.

Tell the user to start it by typing the command: a "yes" starts nothing. When none of these applies, say that there is no command to run next, and stop.
