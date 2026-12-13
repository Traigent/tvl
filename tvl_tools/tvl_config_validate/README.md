# tvl-config-validate

Validates a configuration assignment against a TVL module (schema + structural constraints: rules over the module's tuned variables that restrict which configurations are allowed).

```
tvl-config-validate spec/examples/rag-support-bot.tvl.yml spec/configurations/rag-support-bot.config.yml --json
```

- Exit 0: configuration satisfies domains, structural constraints and the module's derived preconditions. `--json` prints `config_digest`: the SHA-256 of the canonical JSON of the configuration's `assignments`, which an evidence bundle states in `evaluation.config_digest`.
- Exit 5: invalid configuration (schema/domain/constraint failure), or a TVL error such as an unreadable module or configuration
