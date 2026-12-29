---
name: challenge
description: Challenge an idea, plan or spec with rounds of hard questions until it holds. Use when the user asks to challenge, stress-test, poke holes in or grill them on something, or says "challenge cette idée" or "pose-moi des questions".
---

Interview the user relentlessly until you reach a shared understanding. Map it as a **design tree**: every decision branches into the decisions that hang off it.

## Before the first round

Run `adria context` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" context` instead. It names the repositories of this folder: that is where you look up facts, and those are the names to use, along with the words the code already uses. When it names none, reports it is not ready or fails, carry on without it: the challenge needs no Jira.

Ask in the language the user writes in, French or English.

## Rounds

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you have not heard yet. Ask the whole frontier in one round, the questions the rest hang on first, each numbered and with your recommended answer. Then wait for the user's answers before the next round. Rounds are plain text, never a selection menu: the user reads the round as a whole and answers it in one message.

Format a round like so:

```
❓ **Q1** - **<question title>**: <the question, with the choices if any>

➡️ <your recommended answer, and why>

---

❓ **Q2** - **<question title>**: <the question>

➡️ <your recommended answer, and why>
```

Word each question so "yes" ("oui") accepts your recommended answer, and "yes to all" accepts the round, and put one decision in each: one topic the user would want to answer separately. Facets nobody would decide apart may share a question. Ask about behaviour, not file paths, which go stale and mean nothing to the person deciding.

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock the questions that depended on them. Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round. When a round settles a term of the domain, or a decision that is hard to reverse, surprising and the result of a real trade-off, call the Skill tool with `adria-bt:domain-modeling` so it is recorded while it is fresh, without waiting for the user to confirm at the end.

Finding _facts_ is your job. When a frontier question needs a fact from the environment (the code, the git history, `adria ticket get <KEY>` for a ticket the user mentions), dispatch a sub-agent to find it. Ask the user only for what you cannot look up, such as how the users work or what their tools are set to, as an open question with no `➡️` line: a "yes" there would record a guess as a decision. The same holds for the reason behind a recommendation: it comes from the code or from what the user said, and one that rests on how the users work is itself the open question. Do not block on a sub-agent: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

## Done

The session is done when the frontier is empty: every branch of the design tree visited, nothing left silently assumed. Ask the user to confirm you have reached a shared understanding, and act on nothing before they do. When files were written along the way, list them per repository and say they are not committed: they go in on the branch of the ticket this work becomes. Then propose the next step and stop: a bulleted list, one option per item, any slash command in backticks, with a few words on what it does, then a blank line and one `Recommended:` line (`Recommandation :` in French) naming one and the reason in a few words.

- `/adria-bt:spec` writes the outcome up as a spec. Recommend it when the work needs several tickets or several sessions.
- `/adria-bt:tickets` splits it straight into tickets. Recommend it when the work is small.
- `/adria-bt:start <KEY>`, in place of `/adria-bt:tickets`, when the work is one Jira ticket that already exists and fits one session. Recommend it then.

Tell the user to start it by typing the command: a "yes" starts nothing. Leave the spec and the tickets to those skills: write neither here.
