# Context notes

What we send to the model, and ideas for doing it better. The basic data flow comes
first; this page is here so nothing is forgotten.

## Main idea

Providers cache the start of a request and reuse it when it matches exactly. An agent
resends the whole conversation on every request, so:

**Put what never changes first, and only add to the end.**

## Prompt order by provider

Fill this in as each adapter is built. Check the docs again at that point.

### OpenAI (Responses API)

- **Order:** OpenAI's own hidden instructions, tools, developer message, history.
- **Our system prompt is in the wrong place for newer models.** We send it as
  `instructions`. From GPT-6.2 on, these go after the history, are never cached and are
  paid in full on every request. A `developer` message at the start of `input` is cached.
- **Caching:** automatic. Needs at least 1,024 tokens on GPT-5.6 and later.
- **Also breaks the cache:** changing the model, the tools or their order, reasoning
  effort, verbosity, output format, or the parallel tool call setting.
- **Cost on GPT-5.6 and later:** reading costs 0.1x normal input, less on some models.
  Writing costs 1.25x for 30 minutes or 2.5x for 12 hours.
- **Long requests cost more:** on GPT-6 models, input costs 2x and output 1.5x above
  272,000 tokens, according to [models.dev](https://models.dev).
- **Reasoning:** must be sent back with tool results. With `store: false` it comes
  encrypted.
- **Why not Chat Completions:** from GPT-5.4 on, it does not support tool calls with
  reasoning turned on.
- Docs: [caching](https://developers.openai.com/api/docs/guides/prompt-caching),
  [reasoning](https://developers.openai.com/api/docs/guides/reasoning),
  [moving to Responses](https://developers.openai.com/api/docs/guides/migrate-to-responses)

### Anthropic (Messages API)

- **Order:** tools, then system, then messages. A change breaks the cache for
  everything after it.
- **Caching:** turned on by the request, with up to four cache markers.
- **Reasoning:** send each response back exactly as it came. On recent models, changing
  anything before a thinking block can make the request fail.
- Docs: [tools and caching](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching),
  [changing instructions](https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/change-tools-or-instructions)

## To work through later

### Keeping the start the same
- [ ] Keep the time, git branch and open files out of the system prompt. Where should
      they go, and how often should they be updated?
- [ ] Give the harness its own kind of message, so its notes do not look like the user
      typed them.
- [ ] Keep tools and their order fixed for a session. Block a tool when it is called
      instead of removing it.
- [ ] Decide what happens when the user switches model or effort mid-session. Messages
      record their provider and model, so an adapter can tell which reasoning it can
      still send back.

### Sending less
- [ ] Shorten long tool results before they are first sent, never afterwards. How much
      to keep, and from which end?
- [ ] Should `read` show line numbers? They help the model point to a place in a file,
      but cost tokens on every line and can get copied into edits by mistake. They are
      a setting, off for now. Pi and Tau leave them out, Claude Code and opencode
      include them. Test both.
- [ ] Avoid sending the same file twice when it is read again.
- [ ] Decide how much text each tool description is worth.
- [ ] Load rarely used tools only when needed.

### Running out of room
- [ ] Compaction rewrites history and loses the cache. When to do it, and what to keep?

### Stopping halfway
- [x] Keep the text of a reply that the user cancelled.
- [ ] Do the same when a reply fails halfway, as Tau does, so that "continue" works.

### Trust
- [ ] `AGENTS.md` and other project files may contain instructions from strangers.
      Decide where they go and how much the model should trust them.

### Measuring
- [ ] Show the share of input tokens that came from the cache on each request. Every
      idea here should be judged by numbers like that, and by whether the agent still
      does the job.
