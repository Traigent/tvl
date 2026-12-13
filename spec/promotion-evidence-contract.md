# TVL Promotion Evidence Contract

This note fixes the current contract for promotion evidence: the measurement bundle that `tvl-measure-validate` and `tvl-ci-gate` read, and how TVL evaluates chance constraints from it.

## Canonical semantics

- A chance constraint with threshold `theta` and confidence `gamma` is a bound on the **violation rate**.
- Let `k` be the observed number of violations in `n` trials.
- TVL computes the one-sided Clopper-Pearson upper confidence bound on the violation rate and passes iff that upper bound is `<= theta`.

## Canonical measurement bundle

Use one bundle shape for both `tvl-measure-validate` and `tvl-ci-gate`.

```yaml
bundle_id: example.candidate
config_id: example.default
module_id: corp.example
evaluation:
  dataset: s3://datasets/example/holdout.jsonl
  seed: 7
  snapshot_id: "2026-12-01T00:00:00Z"
  config_digest: "d10b629ce0cab8ef72077030f555b1fce3852009932c1e8ff40446bb9b6edd2b"
objective_values:
  quality:
    mean: 0.82
    std: 0.04
    n: 200
  latency_p95_ms:
    samples: [1300, 1280, 1310]
chance_outcomes:
  latency_slo:
    violations: 2
    trials: 200
```

Canonical rules:

- `objective_values.<name>` is a closed object of exactly one form: `samples` (finite numbers, at least one, optional `paired`) or `mean/std/n` (finite mean, finite `std` >= 0, integer `n` >= 2). Never both; any other key, including `p_value` and `delta`, is a schema error. Both arms of one objective use the same form.
- `chance_outcomes.<name>` must provide `violations` and `trials`, with `trials` at least 1; a file with `trials: 0` or no `trials` here is a schema error at load (exit 2). Called from Python with zero trials, the library gate returns the decision `Error` (`zero_trials`).
- `evaluation` states which evaluation set, seed, dataset digest and environment snapshot the numbers come from, and (on the candidate bundle) the digest of the configuration measured. The gate compares it with the module. It is the producer's declaration, not proof.
- The top-level `objectives`, `chance` and `summary` of earlier versions are removed; they are schema errors.
- Quantile metrics use batch-level quantile observations, not raw per-request latencies.

## CLI contract

Primary gate workflow:

```bash
tvl-ci-gate <module> <incumbent-bundle> <candidate-bundle> --config <candidate-config> --json
```

- The module is the source of `objectives`, `promotion_policy`, the constraints and the evaluation set. Pass the composed module when packs apply.
- `--config` is required. The gate checks the candidate's configuration and the evidence identity before any statistic; see `spec/promotion-gate-io.md` section 1.4 for the order and the codes.

Bare symbols in operational preconditions (`derived` constraints), such as `cost_usd <= 5`, are rejected with `derived_invalid_symbol_reference`. Write them as `env.context.cost_usd <= 5`; only `env.context.<name>` symbols are allowed.
