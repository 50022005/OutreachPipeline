# Generic executable adapter

Despite its portable name, this adapter uses `shell=False`. Configure an executable and verified argv list; no shell expansion, interpolation, pipes, or command separators are interpreted by the engine.

The executable must accept a prompt on stdin and return JSON on stdout or the `{output}` file. Optional substitutions are `{model}`, `{schema}`, `{output}`, and `{max_tokens}`. Verify capabilities, authentication, per-invocation quota enforcement, and sandbox behavior independently. A placeholder named max_tokens is not evidence that a quota is enforced.

Unknown usage retains the entire token reservation and is explicitly marked estimated. No generic executable was invoked during Phase 1.
