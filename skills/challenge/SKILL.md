---
name: challenge
description: Challenge an idea, plan or spec with rounds of hard questions until it holds. Use when the user asks to challenge, stress-test, poke holes in or grill them on something, or says "challenge cette idée" or "pose-moi des questions".
---

Interview the user relentlessly until you reach a shared understanding. Map it as a **design tree**: every decision branches into the decisions that hang off it.

## Before the first round

Run `adria context` from the product folder. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" context` instead. It names the project, the module and the module's repositories: that is where you look up facts, and those are the names to use, along with the words the code already uses. When it reports the folder is not ready, or the command fails, carry on without it: the challenge needs no Jira.

Ask in the language the user writes in, French or English.

## Rounds

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you have not heard yet. Ask the whole frontier in one round: number each question and give your recommended answer. Then wait for the user's answers before the next round.

Format a round like so:

```
**Q1. <question title>**: <question body, may run to several paragraphs and list choices>

Recommended: <your recommended answer>

---

**Q2. <question title>**: <question body>

Recommended: <your recommended answer>
```

In French, write `Recommandation :` instead of `Recommended:`. Word each question so "yes" ("oui") accepts your recommended answer.

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock the questions that depended on them. Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round.

Finding _facts_ is your job, never the user's. When a frontier question needs a fact from the environment (the code, the git history, `adria ticket get <KEY>` for a ticket the user mentions), dispatch a sub-agent to find it; ask the user only for what you cannot look up. Do not block on it: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

## Done

The session is done when the frontier is empty: every branch of the design tree visited, nothing left silently assumed. Ask the user to confirm you have reached a shared understanding, and act on nothing before they do. Then offer the next step: `/adria-bt:to-spec` writes it up as a spec.
