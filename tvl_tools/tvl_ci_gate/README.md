# tvl-ci-gate

Offline run of the TVL promotion gate: it reads the module and two measurement bundles and prints a decision. It does not deploy anything. It evaluates t-tests per objective (Welch, or paired when requested), TOST bands (TOST is two one-sided tests: a banded objective passes when the confidence interval for its mean lies strictly inside the target band), Clopper-Pearson bounds for chance constraints (an upper confidence bound on the violation rate), and a multiple-comparison adjustment (`adjust`: default Holm; `BH`, the Benjamini-Hochberg procedure, controls the false discovery rate within each adjusted family of tests (superiority, inferiority) only when those tests are independent or positively dependent, and it does not control the family-wise error rate).

```
tvl-ci-gate spec/examples/rag-support-bot.tvl.yml \
  spec/measurements/rag-support-bot.incumbent.measure.yml \
  spec/measurements/rag-support-bot.candidate.measure.yml \
  --config spec/configurations/rag-support-bot.config.yml --json
```

`--config` is required: it is the candidate's configuration. When organisation packs apply, pass the composed module
(`tvl-compose`): the gate reads the module it is given. A call without the module or without `--config`, or with
`--policy`, is a usage error (exit 2, no decision). The two-file form and `--policy` no longer exist.

Order of checks. Each step lists all of its own issues; the first step that fails decides and later steps do not run.

| Step | Check | Failure |
|------|-------|---------|
| 0 | the module loads and passes its lint errors | lint issues, exit 2 |
| 1 | the module, the configuration and both bundles are well formed | `ok: false`, `error`, `issues` (each with `path`, `message`, `source`); no `code`, no `decision`; exit 2 |
| 2 | the candidate is valid: domains, structural constraints, derived preconditions against the module's pinned environment, and the candidate bundle's `evaluation.config_digest` | `code: invalid_configuration`; exit 2 |
| 3 | the `evaluation` block of both bundles names the evaluation set and snapshot the module pins | `code: evidence_mismatch`; exit 2 |
| 4 | the evidence is in one form and ready (`readiness_issues`) | exit 2, no decision |
| 5 | the statistics: `Error`, then `Reject`, then `NoDecision`, then `Promote` | the decision; exit 0 only for `Promote` |

A check that cannot be evaluated (a registry domain that is not resolved, an environment symbol that is missing) is
`configuration_unevaluable`, never a pass. No solver runs: a valid candidate is a witness that the module is satisfiable.

Input:

- Both bundles carry an `evaluation` block: `dataset`, `snapshot_id` and, when the module pins them, `seed` and `digest`.
  The candidate bundle also carries `config_digest`, which `tvl-config-validate --json` prints: the SHA-256 of the canonical JSON of the
  configuration's `assignments`. **This block is the producer's declaration, not proof.** The gate cannot see how the numbers were produced
  and cannot recompute the digest of a dataset. It catches a bundle from the wrong module, dataset, snapshot or configuration; it does
  not stop a producer who declares the right values and measures something else.
- `objective_values.<name>` is one of two closed forms, never both: `samples` (finite numbers, at least one; `paired: true`
  only with samples of equal length on both arms) or `mean`, `std` (sample standard deviation, >= 0) and `n` (integer >= 2).
  Any other key, including `p_value` and `delta`, is a schema error. Both arms of one objective use the same form
  (`mixed_evidence_form`).
- `chance_outcomes` with `violations` and `trials` (>= 1).

Exit codes:

- Exit 0: the decision is `Promote`. This is the only exit 0.
- Exit 2: the decision is `Reject` or `NoDecision`, or the run could not give a decision (parse or schema failure, invalid configuration, evidence mismatch, measurement bundles not promotion-ready, an undefined check, an unsupported construct), or a usage error.
