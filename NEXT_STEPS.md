# Next steps

Clicky can be developed and tested without API keys. The deterministic mock
backend exercises the daemon, concurrency, persistence, tools, and CLI.

## Keyless milestone

- [x] Persist agent status and logs after every step.
- [x] Reconcile interrupted agents after a daemon restart.
- [x] Add `clicky doctor` for local environment checks.
- [x] Add `clicky workspace ID` to locate generated output.
- [x] Add standard-library tests for the offline execution path.
- [x] Support native Windows using a loopback-only TCP daemon transport.
- [ ] Add a local-model backend behind an explicit configuration flag.
- [ ] Add workspace seeding so an agent can receive a copied project snapshot.
- [ ] Add artifact inspection and cleanup commands.

## Safety before broader use

- [ ] Replace working-directory-only shell isolation with a real OS sandbox or
  container boundary.
- [ ] Add command policy, output limits, and configurable network access.
- [x] Make cancellation terminate active subprocesses.
- [ ] Add atomic or database-backed persistence for heavier concurrency.
- [x] Error when a requested provider is unavailable instead of silently using mock.

## Later provider work

- [x] Make the active Gemini model configurable.
- [x] Make the OpenAI and Anthropic model names configurable when activated.
- [ ] Add retry, timeout, rate-limit, and usage accounting.
- [ ] Add provider contract tests using fake responses, runnable without secrets.
