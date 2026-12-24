---
name: review-comments
description: Let a fresh agent judge comments and docstrings, and find the code they excuse. Use when the owner asks for it, for example "review the comments" or /review-comments src/harness/ai, and at the end of a milestone.
argument-hint: "[files or folders, or nothing for the current change]"
---

# Review comments

The idea of a fresh judge comes from no-comments in pstack, by Lauren Tan
(https://github.com/cursor/plugins/tree/main/pstack), MIT, see LICENSE in this folder.

The rule is under "Comments" in CLAUDE.md. The author of a comment defends it, so a fresh
agent judges it.

Scope: $ARGUMENTS. If that is empty, the current change against `main`, including
uncommitted work.

1. Start a new `Explore` agent, never a fork. Give it the scope and the prompt below, and
   no defence of any comment. For a large scope, start one for each group of folders.

   > Read "Comments" in CLAUDE.md, then every file in the scope completely. Judge each
   > comment and docstring against that rule and against the code. Change nothing. Report
   > only the bad ones, with file:line and the kind:
   >
   > - Wrong: the code does something else. Show the code that proves it.
   > - Excuse: it explains away something that should be fixed. Name the symbol and the
   >   smallest fix at the root: a better name, a type, a test, or no workaround.
   > - Repeat: it says what the name or the line already says.
   > - Will go stale: it names a caller, a number or a plan that can change elsewhere.
   >
   > Also report a `type: ignore`, `noqa`, skipped test, or broad or silent `except`
   > without a reason, and a surprise in the code that a reader must know but no comment
   > tells. When in doubt whether a comment is useful, leave it out of the report.

2. Check every finding against the code. The agent can be wrong.
3. Correct or delete the wrong, repeating and stale ones. Texts the program shows are not
   comments: docstrings under fields with `use_attribute_docstrings`, and `description=`.
4. Do not fix the code behind an excuse yet. Show the owner the smallest fix. Each accepted
   fix is its own small change; the others become Linear issues, named in the comment.
5. Prove that only comments changed: compare the syntax trees without docstrings. Run the
   checks from CLAUDE.md.

Tell the owner what was wrong, and the excuses with their fixes. Only count the repeats.
Leave the change uncommitted.
