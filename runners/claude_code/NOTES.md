# Claude Code adapter

Not found on PATH during 2026-12-01 setup. Flags and authentication are unverified; this adapter is disabled.

After installation, inspect local `claude --help` and relevant non-interactive help. Record the actual version, headless stdin mode, concrete model selection, final JSON/output handling, sandbox/tool restrictions, usage reporting, and authentication status. Set private `verified_argv` to an argv list, not a shell string. Supported substitutions: `{model}`, `{schema}`, `{output}`, `{max_tokens}`; prompt is always supplied on stdin. No flags are guessed by the engine.

Enable only with confirmed authentication, models, budgets, capabilities, and an independently enforced per-call token quota. Current stdout-only usage is conservatively charged as estimated; add a version-tested usage decoder before claiming exact accounting.
