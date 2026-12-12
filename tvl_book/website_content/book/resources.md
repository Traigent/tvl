# Resources · Tools and Plug-ins

TVL ships with a modular toolchain so you can wire validation, linting, and promotion gates into CI/CD. Each tool
lives under `tvl_tools/` in the repository and is installed as its own command (`tvl-validate`, `tvl-lint`, and so
on; see `[project.scripts]` in `pyproject.toml`). There is no single `tvl` wrapper command. Each command can also be
run as a Python module, for example `python -m tvl_tools.tvl_validate.cli <spec>`.

## Command Cheat Sheet

This sheet describes the toolchain of TVL 1.9, the current language version.

| Command | What it Checks |
|---------|----------------|
| `tvl-parse <spec>` | Parses the YAML and prints it as JSON. |
| `tvl-validate <spec>` | JSON Schema validation, then the normative lints. It does not solve constraints. |
| `tvl-check-structural <spec>` | Satisfiability of the structural constraints: prints a satisfying assignment; or, when none exists (UNSAT, unsatisfiable), an UNSAT core, a set of constraints that cannot all hold together; or an undecided result with an issue code when it cannot decide. |
| `tvl-check-operational <spec>` | Derived preconditions against `environment.context`, and that declared `exploration.budgets` are well formed: `max_trials` and `max_wallclock_s` positive, `max_spend_usd` at least 0. |
| `tvl-lint <spec>` | Normative lints (for example missing `min_effect` or duplicate TVARs, the tuned variables a module declares). It reports diagnostics; it does not reformat YAML. |
| `tvl-ci-gate <module> <incumbent> <candidate> --config <config>` | Offline promotion gate: checks that the candidate's configuration is valid for the module, checks that both bundles name the module's pinned evaluation, then compares incumbent and candidate measurement bundles (files of measured results: objective statistics and chance or monitor counts) under the module's promotion policy and prints `Promote`, `Reject`, `NoDecision` or `Error`. `--config` is required. |
| `tvl-measure-validate <module> <config> <measurements>` | Checks a configuration and its measurement bundle against the module. |
| `tvl-config-validate <module> <config>` | Checks a configuration assignment against the module's domains and constraints. |
| `tvl-compose <overlay>` | Flattens an overlay chain into one module and checks the narrowing rules. An overlay is a file that changes a base module; the narrowing rules refuse the widenings the composer checks, such as adding enum values or raising a budget. Not every change is checked, and a waiver allows removing a clause; see [Overlay narrowing checks](../../../docs/reference/language.md#overlay-narrowing-checks). |
| `tvl-compile-runtime <module> --token-map <map> --out-dir <dir>` | Compiles a module or pack (a separate document of requirements and monitors that an organization applies across agents) into a version-tagged runtime contract and local artifacts. `--token-map` and `--out-dir` are required. |
| `tvl-microsim-bridge <spec>` | Generates `microsim_presets.json` for the Orientation RAG interactive lab. It reads a legacy `configuration_space` block, not `tvars` (see the [lab page](../microsims/orientation-rag-circuit/index.md)). |

!!! hint "Combine Commands"
    One suggested setup: run `tvl-validate` and `tvl-check-structural` on every pull request, and run
    `tvl-ci-gate` before deployment on measurement bundles for the incumbent and the candidate. The gate's decision
    is a statistical test result: it is only as sound as the evidence in the bundles and the assumptions of the
    tests. It checks that each bundle names the module's pinned evaluation, and cannot check that the numbers are true (see [formal semantics §9](../../../formalization/tvl-formal-semantics.md)).

## Tooling Workflow

1. **Local Editing:** run `tvl-validate tvl_book/examples/ch2_hello_tvl.tvl.yml` while iterating.
2. **Pre-Commit Hooks:** add `tvl-lint` (normative lints) and `tvl-check-structural` (constraint satisfiability).
3. **CI Pipeline:** run `tvl-ci-gate` alongside simulation tests and, if you use one, a dataset check such as DVL
   (a data-validation layer that is not part of TVL).
4. **Deployment:** an integration such as Traigent (whose optimizer, TVO, reads TVL; see
   [Chapter 5](chapter-05-integration.md)) can keep the validation reports with the promotion manifest.

## Interpreting Validation Output

### Structural Checks

```bash
tvl-check-structural spec.tvl.yml
```

Example output for a module whose constraints `temperature <= 0.2` and `temperature >= 0.6` conflict:

```
Structural constraints UNSAT.
- constraints.structural.0
    expression: temperature <= 0.2
      clause: temperature <= 0.2
- constraints.structural.1
    expression: temperature >= 0.6
      clause: temperature >= 0.6
```

!!! info "How to read it"
    - The first line is the result: satisfiable (followed by one satisfying assignment) or UNSAT.
    - For UNSAT, each entry is a constraint in the reported core, located by its path in the module. The core
      may be approximate and is not necessarily minimal.
    - The command exits 0 when the constraints are satisfiable and 2 otherwise (including when satisfiability
      is undecided). Use `--json` for machine-readable output.

### Operational Checks

```bash
tvl-check-operational tvl_book/examples/ch1_motivation_experiment.tvl.yml
```

Example output after raising `environment.context.gateway_baseline_latency_ms` to 400, which breaks the derived
precondition `env.context.gateway_baseline_latency_ms <= 250`:

```
Operational feasibility failed.
- derived_constraint_violation: [(1.0, 'env.context.gateway_baseline_latency_ms')]=400.0 violates constraint <= 250.0 (['constraints', 'derived', 0, 'require'])
```

!!! info "Remediation steps"
    - A derived-constraint violation means the declared environment does not meet a precondition: fix the
      environment values or the precondition.
    - A budget error means a declared `max_trials` or `max_wallclock_s` is not positive, or `max_spend_usd` is
      negative (0 is allowed). The check does not estimate
      cost and does not look at external policy limits or datasets.

### CI Gate Summary

`tvl-ci-gate <module> <incumbent> <candidate> --config <config>` reads the module's objectives and promotion policy, two
measurement bundles and the candidate's configuration. Text output starts with `Decision: <Promote|Reject|NoDecision|Error>` and a `Reason:` line.
For `Promote`, `Reject` and `NoDecision` these are followed by any warnings and an `== Evidence Summary ==` block;
for `Error` the gate prints only those two lines. If a bundle is not promotion-ready, it prints the readiness issues
instead. Promotion-ready means the bundle matches the module and carries the evidence the module requires; it says nothing about whether the candidate would win the promotion. A configuration that is not valid for the module, or a bundle whose `evaluation` block differs from the module's, is refused with a code (`invalid_configuration`, `evidence_mismatch`) and no decision.

The exit code follows the decision: 0 for `Promote`, 2 for `Reject`, `NoDecision`, `Error`, a bundle that is not
promotion-ready, or any other error.

### Exit Codes

- `0` – success under the tool's contract (no issue, or only `info` issues; `Promote` for the gate).
- `2` – a validation or parse failure, any reported `error` issue, a `warning` issue from the checking tools
  (`tvl-validate`, `tvl-lint` and similar), or a gate decision other than `Promote`. `tvl-compile-runtime` stops
  on errors only: it reports warnings and still exits 0.
- `5` – `tvl-config-validate` only: the configuration fails validation or uses a construct it refuses.

Exit 1 is not a defined outcome. See the [error code reference](../../../docs/reference/error-codes.md#exit-codes).

## Further Reading

- [Formal semantics](../../../formalization/tvl-formal-semantics.md) — normative for the constructs it covers; its §1.4 (Scope of Formal Guarantees) lists what it leaves out, such as `cvars`, `policies` and `composites`, which the accepted RFCs define.
- [Accepted RFCs](../../../formalization/) — the design records for the language versions (RFC 0001 to RFC 0015); `formalization/README.md` gives the status of each.
- [Language reference](../../../docs/reference/language.md) — fields, rules and diagnostics in one place.
