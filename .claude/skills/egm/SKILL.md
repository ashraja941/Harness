---
name: egm
description: Let a fresh agent critique a finished plan before it is built (elephant-goldfish model). Use only when the owner asks for it, for example "ask the EGM to review this" or /egm ASH-51. Not for finished code; that is /code-review.
argument-hint: "[Linear issue, file, or nothing for the plan we just made]"
---

# EGM: a fresh reader checks the plan

You are the elephant: you know the whole conversation. The goldfish knows only what is
written down, so it notices what we forgot to write.

The plan to check: $ARGUMENTS. If that is empty, use the plan we just finished. If it is
unclear which plan is meant, ask.

Change nothing, in Linear or in the repository, until the owner agrees.

1. Load the plan again from where it is written. If it exists only in this conversation,
   write it out in full and show it to the owner first. Plans that will be built together
   are checked together.
2. Start one new `Explore` agent, never a fork, because a fork knows this conversation.
   Give it the prompt below and the text of the plan, word for word. Add no reasons,
   hints or opinions of your own.

   > You will build this plan tomorrow. You were not in any discussion about it. Change
   > nothing and do not use the network. Read the plan, then CLAUDE.md, docs/plan.md and
   > the code the plan touches. Report in plain, short English:
   >
   > 1. Understood: what will change and why, in at most five sentences.
   > 2. Findings: what is missing, contradictory or wrong, so that you would have to stop
   >    and ask, or guess. For each: the sentence or file:line, why it matters, and the
   >    smallest text that would settle it. Mark it Blocks, Guess, or Wrong (it
   >    contradicts itself, the code or CLAUDE.md).
   >
   > At most ten findings, most important first. Leave out style, extra features and what
   > the repository already answers. If the plan names an issue you cannot read, say what
   > you would need from it. An empty list is a good result.

3. Check "Understood" and every finding yourself, against the code and the linked issues.
   The goldfish can be wrong.
4. Look in the other direction: which decisions from this conversation are missing from
   the plan, or written differently? The goldfish cannot see these.
5. Show the owner one short list, most important first, and then stop. For each finding,
   say which it is:
   - change the plan, with the exact new text
   - the owner decides, with your suggestion
   - no change, with the reason or the place that already answers it

   End by saying whether the plan is ready to build once these are settled.

After the owner agrees, update the plan where it lives. Do one round only, unless the owner
asks for another, and do not start building until the owner says so.
