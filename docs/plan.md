# Plan

A rough direction, not a contract. We change it when we learn something.

## Goal

A coding agent we would actually use, where the owner can explain every part: what the
model is sent, how tools run, how files are read and changed, and what happens when the
context fills up.

## How each milestone goes

1. **Compare.** Look at how Tau and other agents solve it, and what is good or bad there.
2. **Decide.** Settle the open questions listed under the milestone.
3. **Build.** Small changes, each reviewed before it is committed.
4. **Run it.** Use the result together and check it against "Done when".
5. **Update this page** before starting the next one.

## Where we are

**Finished:** the types. Messages, provider events, agent events, the provider interface
and a fake provider.

**Next:** milestone 1.

## Milestones

### 1. Skeleton

The whole data flow from prompt to answer, with a fake model.

- The agent loop
- Something that owns the history between runs
- A basic `read` tool
- A frontend that prints every event

**Decide:** Does one failing tool stop the others? What is the turn limit?

**Done when:** one command runs a scripted conversation and prints the sequence shown in
`docs/events.md`.

### 2. A real model

Swap the fake for OpenAI without changing anything above it.

- Build the request
- Read the stream
- `--trace`, which saves every request and response
- Settings: API key, model, effort
- Retries for temporary failures

**Decide:** Which model is the default? Where do settings live?

**Done when:** it answers a question about this repo using `read`, and we can open the
trace and explain every part of it.

### 3. A conversation

Talk to it, and let it explore but not change anything.

- Commands from the frontend: prompt and cancel
- An interactive terminal frontend
- Tools to list and search files, with the same folder and `.env` rules as `read`
- Better reading. Today `read` returns a whole text file or refuses it:
  - **Part of a file:** let the model choose where to start and how many lines it wants,
    and tell it how much is left. Today, files over 100 KB are refused.
  - **Types of file:** today, anything that is not UTF-8 text gets the same "not a text
    file" error. Recognize common types, such as images, PDFs and notebooks, then decide
    for each one whether to read it, convert it, or explain why not. Also decide what to
    do with text in other encodings, such as UTF-16.

**Decide:** What happens to half a reply after a cancel? How much does `read` return when
the model does not say? Which types of file are worth supporting?

**Done when:** we can ask several questions in a row about a repo we do not know, and
stop it halfway without breaking anything.

### 4. Changing things

The first version that is useful for real work.

- Asking the user for approval
- `write` and `edit`
- A shell tool with live output and a time limit
- `.env` files: `read` refuses them for now. Let the user approve it instead, and make
  sure the shell tool cannot be used to get around it

**Decide:** What needs approval, and what can be remembered? How does `edit` find the
place to change? Which shell do we use on Windows?

**Done when:** it fixes a small bug in this repo, and nothing changed without approval.

### 5. Context

Decide carefully what the model sees. The questions are in `docs/context-notes.md`.

- The system prompt
- Project instructions from `AGENTS.md`
- Notes from the harness, such as a changed git branch
- A view of what fills the context, what it costs, and how much was cached

**Decide:** The checklist in the context notes.

**Done when:** we can say what every part of the context is for, and show with numbers
that caching works.

### 6. Sessions

- Save each conversation to a file as it happens
- Resume one

**Decide:** What has to be saved so that a resumed request is exactly the same?

**Done when:** we can close it halfway through a task and continue later.

### 7. Compaction

- Notice when the context is nearly full
- Replace old messages with a summary

**Decide:** What must never be lost? When is it worth losing the cache?

**Done when:** a task too long for one context still finishes.

### 8. Prove the design

- A second provider
- A second frontend

**Done when:** both work without changes to the agent layer.

## Maybe later

Not planned, so they should not shape the code yet: running tools in parallel, images,
subagents, MCP, skills, a sandbox, and running the backend as a server.
