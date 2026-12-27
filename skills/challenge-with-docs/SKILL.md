---
name: challenge-with-docs
description: Challenge an idea, plan or spec in rounds of hard questions, writing the glossary and the decision records as the answers settle them.
disable-model-invocation: true
---

Call the Skill tool twice, for `adria-bt:challenge` and `adria-bt:domain-modeling`, before anything else. If one does not load, read `${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md` instead.

`challenge` runs the session and does all the asking: what `domain-modeling` notices, or a decision record it offers, becomes a question of the round. What a round settles is written before the next round is asked, with one line telling the user which terms went into which file.

Before the first round, read the glossary (`GLOSSARY.md`, or every context `GLOSSARY-MAP.md` lists) and the titles of the decision records in each repository of the product: those `adria context` names, or those of the working folder when it is not ready. Ask in the glossary's words. A word the user used against the glossary, or a plan that goes against a record, is a question of the first round.

With no repository to write in, say that nothing will be recorded, and carry on with `challenge` alone.

## Documenting a repository

When the user points at a repository rather than an idea ("document this repository", "documente ce dépôt"), the design tree is the domain itself. Read the code first, then ask which of its words are the right ones and what they mean, starting with those the others are defined with. The tree is visited when every business concept the code names has its entry or was left out by the user.

With nothing to build, end without the list of next steps: say that the files stay uncommitted until a ticket's branch takes them, and that there is no command to run next.

## Done

Before `challenge`'s list of next steps, add one line: what was decided but is neither a term nor a decision record lives only in this conversation, so the next command is to be typed here.
