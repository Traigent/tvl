# TVL Language Reference for AI Agent Requirements

This page is a friendly guide to TVL.

TVL specifies the allowed design space and desired properties of an AI agent. It does not prescribe the build process or search algorithm used to produce a candidate. Instead of treating TVL as a bag of keywords, this reference teaches the language by following one concrete agent all
the way through: a simple campus FAQ RAG (retrieval-augmented generation) system, which retrieves relevant documents and gives them to the model with the question. As you read, the example gives each TVL block a job, so the later
rules feel grounded instead of abstract.

If you are new to TVL, start with the example below and read it top to bottom once before diving into the rest of the
sections.

!!! note "Language version"
    This reference describes the core constructs of TVL, which is currently at version **1.9**. TVL 1.1 added calibrated variables (`cvars`), operational `policies`, and `promotion_policy.require_calibration` (RFC 0001); TVL 1.2 added `composites` (RFC 0002); TVL 1.3 added runtime `requirements`, `monitors`, `responses` and `tvl_pack` (RFC 0003, described below); TVL 1.4 added reactive outcome notifications, undecided-run notifications and notification guards (RFC 0004, described below; accepted 2026-10-21); TVL 1.5 added breach persistence and census aggregates (RFC 0005, described below; accepted 2026-10-23); TVL 1.8 added Requirements and Realizations (RFC 0013, described [below](#tvl-18-requirements-and-realizations); accepted 2026-12-07). All are conservative extensions, so a module that uses none of them (nor ownership `scope` for TVARs, the tuned variables declared under `tvars`, also added in 1.1) is also a valid 1.0 module. The RFCs live in `formalization/`, and diagnostic codes are listed in the [error code catalog](https://github.com/Traigent/tvl/blob/main/docs/reference/error-codes.md), which states which tools it covers.

## A Small RAG Agent

The following example shows a simple RAG question-answering agent for a campus FAQ system. The agent retrieves a few
passages, sends them to a small model, and answers student questions. We want TVL to experiment with only a few tuned
variables: which model to use, how many passages to retrieve, and how much randomness to allow in the final answer.
Whether a chosen configuration is acceptable is judged separately by the declared rules, operational checks, and
promotion policy.

This is the right size for learning the language: it is small enough to read end-to-end, but concrete enough that
every field has an obvious job.

To follow along, download the example and keep it in your working directory as `hello_tvl.yml`.

Full file:

*   [`/examples/hello_tvl.yml`](/examples/hello_tvl.yml)

```yaml
tvl:
  module: book.quickstart.simple_rag_qa

environment:
  snapshot_id: "2025-01-20T00:00:00Z"
  bindings:
    retriever_index: campus-faq-v1
    llm_gateway: us-east-1

evaluation_set:
  dataset: s3://datasets/campus-rag/dev.jsonl
  seed: 2025

tvars:
  - name: model
    type: enum[str]
    domain: ["gpt-4o-mini", "claude-3-haiku"]

  - name: retriever.k
    type: int
    domain:
      set: [3, 5, 8]

  - name: temperature
    type: float
    domain:
      range: [0.0, 0.6]
      resolution: 0.1

constraints:
  structural:
    - when: "retriever.k = 8"
      then: "temperature <= 0.3"

objectives:
  - name: answer_accuracy
    metric_ref: metrics.answer_accuracy.v1
    direction: maximize
  - name: latency_p95_ms
    metric_ref: metrics.latency_p95_ms.v1
    direction: minimize

promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  adjust: holm
  min_effect:
    answer_accuracy: 0.01
    latency_p95_ms: 50

exploration:
  strategy:
    type: grid
  budgets:
    max_trials: 24
    max_wallclock_s: 900
```

One distinction will help for the rest of the page. TVL operates on three different levels:

*   **Design space**: `tvars` plus `constraints.structural` describe the configurations TVL is allowed to explore.
*   **Operating assumptions**: `environment.bindings`, `environment.context`, and `constraints.derived` describe what infrastructure is pinned and which numeric operating assumptions must hold before the study runs.
*   **Evaluation and acceptance criteria**: `objectives`, `promotion_policy`, and `chance_constraints` declare what to measure and what is good enough to ship. The observed results come from evaluation; they are not part of the module.

How to read it:

*   `environment` tells you which environment snapshot this agent was evaluated against: which retriever index and gateway were active while this study ran.
*   `evaluation_set` tells you which question set supplies the evidence. This is the shared evaluation set used to compare candidate settings fairly.
*   `tvars` lists the knobs TVL is allowed to tune. In this example, TVL can choose the model, retrieval depth, and answer randomness.
*   `constraints.structural` encodes constraints between design choices. If we retrieve a lot of passages (`retriever.k = 8`), we require lower temperature as a design restriction. Whether answers stay grounded must be measured separately.
*   This first example stops at structural rules. Operational preconditions come later, once the basic module shape is already clear.
*   `objectives` say what we are trying to improve: answer quality goes up, latency goes down.
*   `promotion_policy` says when an apparent improvement is strong enough to trust before rollout.

Useful first commands:

```bash
tvl-validate hello_tvl.yml
tvl-check-structural hello_tvl.yml --json
tvl-check-operational hello_tvl.yml --json
```

On this starter file, `tvl-check-operational` should succeed without much drama. That is intentional: the example is
teaching the core module shape first, not operational-precondition design.

<details>
<summary>Open a quick map of the top-level TVL blocks</summary>

A TVL module is usually organized as:

*   **Agent requirements**: which design choices may vary and which combinations are admissible
*   **Evaluation contract**: which evaluation set and metrics define observed properties
*   **Acceptance contract**: which evidence is required before a candidate can be accepted or promoted

*   `tvl`
*   `environment`
*   `evaluation_set`
*   `tvars`
*   `constraints`
*   `objectives`
*   `promotion_policy`
*   optional `exploration`

At minimum, the schema requires `tvl`, `environment`, `evaluation_set`, `tvars`, `objectives`, and `promotion_policy`.
</details>

## Module Header

The header tells tooling what this module is.

### `tvl`

The `tvl` block identifies the module itself.

Key field:

*   `module`: stable module identifier such as `corp.support.rag_bot`

Example:

```yaml
tvl:
  module: corp.support.rag_bot
```

## Environment

`environment` records the environment snapshot that the module was evaluated against. It has two different jobs:

*   `bindings` pin the concrete artifacts or services this study used.
*   `context` supplies the numeric operating assumptions that operational preconditions may read.

That separation matters because TVL is operating at different levels. A retriever index ID is something you pin for
reproducibility. A provider price or baseline gateway latency is a numeric operating assumption. Neither of those is a
tuned variable, and neither is a measured outcome.

Key fields:

*   `snapshot_id`: required RFC3339 timestamp that labels the environment snapshot
*   optional `bindings`: opaque deployment references such as retriever indexes, gateway regions, or catalog versions
*   optional `context`: numeric environment facts used by operational preconditions

Example:

```yaml
environment:
  snapshot_id: "2025-01-15T00:00:00Z"
  bindings:
    retriever: bm25-v3
    llm_gateway: us-east-1
  context:
    gateway_baseline_latency_ms: 180
    provider_input_price_usd_per_1k_tokens: 0.03
```

Rules that matter:

*   Put **operational facts** here, not optimization knobs. If the runtime is allowed to tune it, it belongs in `tvars`.
*   Use `bindings` for opaque references you want to pin for reproducibility. These are not tuned, and they are not valid numeric symbols in operational preconditions.
*   Use `context` for numeric environment facts that operational preconditions may check through `env.context.*`.
*   Update the environment snapshot when operational assumptions change in ways that affect feasibility or interpretation of results.

Why `bindings` exist:

*   They record the concrete artifacts or service endpoints the study used.
*   They make evaluation results easier to interpret later: if quality shifts, you can check whether the recorded retriever index or gateway changed.
*   They help keep infrastructure changes from being confused with tuning progress. This holds only when the recorded identifiers match the artifacts actually used; TVL does not check that.
*   They keep those opaque references out of operational arithmetic, which should be reserved for numeric environment facts.

## Evaluation Set

`evaluation_set` defines the shared evaluation set used to compare candidates fairly. It tells the runtime which dataset or benchmark slice supplies the evidence for objective measurements and promotion decisions.

Key fields:

*   `dataset`: required canonical identifier or URI for the evaluation corpus
*   `seed`: optional integer seed for reproducible sampling, ordering, or stochastic execution
*   `version`, `examples`, `holdout` (`dataset`, `seed`, `digest`, `examples`, `sealed`): TVL 1.8 keys that declare the Holdout and count the examples in each partition; see [TVL 1.8: Requirements and Realizations](#tvl-18-requirements-and-realizations). In a 1.8 module `dataset` must be an identifier or URI with no whitespace

Example:

```yaml
evaluation_set:
  dataset: s3://datasets/support-tickets/dev.jsonl
  seed: 2025
```

Rules that matter:

*   Keep the evaluation set fixed while comparing candidate configurations in the same study.
*   If you switch datasets, slices, or benchmark protocols, treat that as new evidence rather than a continuation of the same comparison.
*   Store the evaluation-set reference here, not measured outcomes. Observed metrics belong in measurement artifacts, not in the module.
*   Keep `dataset` explicit even for internal or generated benchmarks so promotion decisions remain auditable.

## What The Verifiers Are Checking

As soon as you start running TVL tools, you will see words like `SAT`, `operational`, and `promotion`. These are
three different questions about the same module.

1. **Structural question**: does this spec describe at least one legal configuration?
2. **Operational question**: given the declared environment snapshot, do the operational preconditions hold, and are the declared budgets well-formed?
3. **Promotion question**: after evaluation, is the candidate strong enough to ship?

For the RAG example:

*   the **structural** check asks whether there is at least one valid combination of `model`, `retriever.k`, and `temperature`
*   the **operational** check asks whether the environment snapshot still satisfies the declared operational requirements and runtime assumptions
*   the **promotion** step happens later, once measurements have been collected

When TVL says **SAT**, it means the answer to the structural question is yes. There is at least one legal assignment of
the tuned variables. When TVL says **UNSAT**, it means the structural rules contradict each other, so the search space
is empty and optimization should not begin.

<details>
<summary>Open the tool-by-tool verifier split</summary>

The user-facing verifier split is:

*   `tvl-check-structural`: checks structural satisfiability and may return a witness assignment (one configuration that satisfies every structural constraint) or an UNSAT core (a set of constraints that already cannot all hold under the declared domains)
*   `tvl-check-operational`: checks operational preconditions (`constraints.derived`) and declared budgets (positive `max_trials` and `max_wallclock_s`, `max_spend_usd` at least 0); it does not establish that the search can finish within them
*   `tvl-measure-validate` and `tvl-ci-gate`: validate measured evidence and promotion readiness after evaluations have run

More detailed references:

*   [Semantics and Verification Reference](/specification/verification-reference)
*   [Constraint Language Reference](/specification/constraint-language)
</details>

## TVAR Declarations

Each TVAR declares:

*   `name`
*   `type`
*   `domain`

### Supported Types

| Type | Notes | Example |
| :--- | :--- | :--- |
| `bool` | Boolean choice | `[true, false]` |
| `int` | Integer domain | `range: [1, 10]` |
| `float` | Numeric domain; a `range` may give a `resolution` (default 0.001, see below) | `range: [0.0, 1.0]`, `resolution: 0.1` |
| `enum[str]`, `enum[int]`, `enum[float]` | Finite enumerations | `["gpt-4o", "gpt-4o-mini"]` |
| `tuple[...]` | Structured tuple values | `tuple[int, float]` |
| `callable[ProtoId]` | Registry-backed executable choices; `ProtoId` is a protocol identifier, the interface every choice implements (here `RerankerProto`) | `callable[RerankerProto]` |

Every member of an `enum[T]` domain must have the element type `T`: strings for `enum[str]`, integers for `enum[int]`, and integers or floats for `enum[float]`. Booleans are not numbers, and strings are not converted, so `"3"` is not an `int`. The schema enforces this for direct arrays and `domain.set`, including modules loaded by `tvl-config-validate` and `tvl-check-structural`; registry references are unchanged. `tvl-validate` and `tvl-lint` report a mismatch as `invalid_enum_domain`, naming the TVAR and offending value. JSON Schema counts an integral number such as `3.0` as an integer, whereas YAML loads `3.0` as a Python float: schema-only consumers accept this representation in `enum[int]`, but the lint rejects it.

### Domain Shapes

TVL examples and schema support these common domain styles:

*   `set`: explicit discrete values
*   `range`: numeric interval
*   `resolution`: step size for numeric ranges

`resolution` is optional on a `range` (formal semantics `formalization/tvl-formal-semantics.md` section 2.4, and `range_spec` in `spec/grammar/tvl.ebnf`). If it is omitted, the step is 1 for an `int` range and 0.001 for a float range. A given `resolution` sets the grid: the domain is `a`, `a + r`, `a + 2r`, … up to `b` (Definition 3.6). Inside a tuple component, the schema still requires a `resolution` for a float range (`$defs/TupleRange` in `spec/grammar/tvl.schema.json`). Enumerated float choices (`enum[float]` or a `set`) need no resolution, and the optional validity domain of a `cvar` is a closed interval that does not use one.
*   `registry`: lazy lookup for callable domains
*   `filter` and `version`: specialization-time filters for registry-backed domains

Example:

```yaml
tvars:
  - name: reranker
    type: callable[RerankerProto]
    domain:
      registry: corp.rerankers
      filter: "category = 'neural'"
      version: ">=1.0.0"

  - name: temperature
    type: float
    domain:
      range: [0.0, 1.0]
      resolution: 0.1
```

!!! note "Callable and registry-backed domains"
    These forms are supported by current TVL tooling, but the linter marks them as outside the formally verified subset. Expect warning-level diagnostics such as `unverifiable_callable_type` and `unverifiable_registry_domain`.

!!! note "cvars, policies, and composites (RFC 0001/0002)"
    The Lean proof tree (`proofs/`) predates RFC 0001 (`cvars`/`policies`) and RFC 0002 (`composites`) and has not yet been extended to cover them; the machine-proved results do not apply to modules using these constructs. The linter reports this with the info diagnostic [`outside_proved_subset`](https://github.com/Traigent/tvl/blob/main/docs/reference/error-codes.md#outside_proved_subset), emitted once per construct family present (`cvars`, `policies`, `composites`). Info diagnostics are printed and included in JSON output but never affect `ok` or the exit status. See `formalization/tvl-formal-semantics.md` §1.4 for the disclosure.

### Specification, tooling and proof coverage

The table separates language definitions and tool support from machine proofs. See `proofs/PROOF_SUMMARY.md` for theorem-by-theorem scope and recorded build limitations; no row certifies the complete Python implementation.

| Construct | Specified | Validated by tooling | Implemented | Machine-proved scope |
|---|---|---|---|---|
| Core TVARs, constraints, objectives, promotion | Formal semantics §§2–9 | Schema/lints; structural, operational and evidence checks have separate roles | Core checkers and promotion gate | Finite core type soundness, encoding and dominance models; not the whole implementation |
| Callable/registry domains | Core reference | Schema/lints; warnings mark the unverified subset | Registry-backed tooling | Outside the verified core subset |
| `cvars`, `policies` | RFC 0001 | Schema/lints | Declaration validation; agent execution is outside this claim | Not modeled in the Lean tree; reported by the info diagnostic `outside_proved_subset` |
| `composites` | RFC 0002 | Schema/lints | Declaration validation; agent execution is outside this claim | Not modeled in the Lean tree; reported by the info diagnostic `outside_proved_subset` |
| Runtime requirements, monitors, responses | RFC 0003; formal semantics §12 | Runtime schema/lints/composition | Language compiler and verdict join; evaluators/controllers are separate | Abstract predicates, declarations and verdict algebra; no evaluator/controller certification |
| Reactive notifications/guards | RFC 0004 | Runtime schema/lints | Language/compiler support | Selected guard/identity theorems; no execution or lifecycle proof |
| Persistence/census aggregates | RFC 0005 | Runtime schema/lints | Language/compiler and aggregate/persistence support | Selected persistence and exact-mean theorems; not Python arithmetic certification |

## Constraints

TVL separates constraints into structural rules and operational preconditions (`constraints.derived`).

### Structural Constraints

Structural constraints are formulas over TVARs. They define the structurally feasible search space and are the part checked by the structural solver (`tvl-check-structural`, which uses OR-Tools CP-SAT; any solver that gives the same answers may be used).

Forms:

*   implication sugar: `when` + `then`
*   standalone formula: `expr`

Operators:

*   comparison: `=`, `!=`, `<`, `<=`, `>`, `>=`
*   logic: `and`, `or`, `not`
*   membership: `in`

Example:

```yaml
constraints:
  structural:
    - when: routing_model = "llm"
      then: max_hops <= 3
    - expr: fallback_threshold >= 0.5
```

### Operational Preconditions (`constraints.derived`)

Operational preconditions are **environment-only** linear predicates used in operational validation. Use them to
declare required numeric operating conditions the current environment snapshot should satisfy before a study proceeds.
They are not structural formulas over TVARs, and they are not a place to encode objective thresholds or measured
runtime outcomes.

Reference numeric environment symbols through `env.context.*`. `environment.bindings` is for opaque deployment
references and must not appear in operational arithmetic.

```yaml
constraints:
  derived:
    - require: env.context.gateway_baseline_latency_ms <= 250
    - require: env.context.provider_input_price_usd_per_1k_tokens <= 0.05
```

!!! note "Not CEL"
    Structural constraints use TVL's typed formula language, not CEL (Common Expression Language, the expression language used by some policy and configuration systems). Write `model = "gpt-4o"` rather than `params.model == "gpt-4o"`.

## Objectives

TVL supports two objective forms:

### Standard Objectives

Use `direction: maximize` or `direction: minimize`.

```yaml
objectives:
  - name: quality
    metric_ref: metrics.quality.v1
    direction: maximize
  - name: latency_p95_ms
    metric_ref: metrics.latency_p95_ms.v1
    direction: minimize
```

Optional field:

*   `metric_ref`: stable evaluator metric identifier such as `metrics.latency_p95_ms.v1`

Use `metric_ref` when you want the spec to say exactly which metric definition computes the objective. Keep it
declarative: point to a metric contract or registry key, not to a Python function path or shell command.

### Banded Objectives

Use `band` when success means staying within a target interval rather than strictly maximizing or minimizing. TVL uses `TOST` (two one-sided tests) for these banded checks: the check passes when the evidence shows, at significance `alpha`, that the metric's mean lies inside the target interval.

```yaml
objectives:
  - name: response_tokens
    metric_ref: metrics.response_tokens.v1
    band:
      target: [50, 200]
      test: TOST
      alpha: 0.05
```

A band's `alpha` is optional: a band without one uses `promotion_policy.alpha`. The alpha in force must be above 0 and below 0.5.

## Promotion Policy

`promotion_policy` defines how a candidate is compared against an incumbent: the existing baseline configuration that the candidate would replace.

Key fields:

*   `dominance`: TVL requires `epsilon_pareto`: the candidate must be no worse than the incumbent on any objective by more than that objective's epsilon, and better on at least one by more than its epsilon
*   `alpha`: significance budget
*   `min_effect`: non-negative per-objective epsilon values, the margins used by `epsilon_pareto`
*   `adjust`: optional multiple-testing adjustment (`none`, `bonferroni`, `holm`, `BH` for Benjamini–Hochberg)
*   `chance_constraints`: optional hard confidence-based constraints

Example:

```yaml
promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  adjust: holm
  min_effect:
    quality: 0.01
    latency_p95_ms: 50
  chance_constraints:
    - name: latency_slo
      threshold: 0.05
      confidence: 0.95
```

Here `latency_slo` names a violation-count measurement. The evidence bundle binds it by name under `chance_outcomes`, with `violations` and `trials`. The evaluator contract must define the violation event, eligible population and trial denominator; the name alone defines none of these.

`threshold: 0.05` bounds the violation rate, not latency. The constraint passes only when the one-sided Clopper–Pearson upper bound at confidence `0.95` is at most `0.05`. The gate computes this bound separately for each constraint on the candidate's counts. Confidence is separate from promotion `alpha` and does not establish coverage across candidate selection.

Missing named measurements or required counts make CLI evidence not promotion-ready (`missing_chance_counts`), before a decision is evaluated. Evaluated chance results with positive trials whose upper bound exceeds the threshold, including inconclusive ones, fail the constraint and lead to `Reject`. Zero trials is different: the chance check is undefined without trials (formal semantics §9.6, Definition 9.8), so the gate returns the decision `Error` with the code `zero_trials`, neither `Reject` nor `NoDecision`, before any other decision branch. With canonical `chance_outcomes`, a `trials` of 0 or a missing `trials` is a schema error when the file is loaded (exit 2, no `decision`). The top-level `chance` summary is removed from the bundle and is a schema error. The library function `epsilon_pareto_gate` returns `Error` with `zero_trials` for a candidate outcome with `trials: 0` or no `trials` key; `trials: null` is malformed evidence. When the gate returns `Error`, `tvl-ci-gate` prints `Decision: Error` and exits 2.

### Chance constraints and promotion monitors

Chance constraints provide a hard acceptance filter: every non-pass rejects. (A chance constraint with zero trials has no defined check: the gate returns `Error`, not `Reject`.) Promotion monitors express runtime-style requirements on evaluation-set evidence and distinguish demonstrated breaches (`BREACHED`, mapped to `Reject`) from inconclusive evidence (`UNKNOWN`, mapped to `NoDecision`). Neither replaces the other. Formal semantics §12.7 and Theorem 12.3 specify the combined gate:

| Legacy promotion decision | Any promotion monitor `BREACHED` | No breach, any `UNKNOWN` | All monitors `MET` (or none) |
|---|---|---|---|
| `Reject` | `Reject` | `Reject` | `Reject` |
| `NoDecision` | `Reject` | `NoDecision` | `NoDecision` |
| `Promote` | `Reject` | `NoDecision` | `Promote` |

Validation errors remain errors before this join; a gate `Error` such as `zero_trials` is returned before it. The specification states no preference for which construct new modules should use; choose according to the intended treatment of inconclusive evidence.

Notes:

*   Standard objectives should have a `min_effect` entry.
*   Banded objectives do not need a `min_effect` entry.
*   Chance constraints are expressed as threshold + confidence pairs over named metrics.
*   `metric_ref` is optional, but recommended for production-facing specs because it links each objective to the metric contract that computes it.

## Legacy Implementation Hints (`exploration`)

`exploration` is retained for compatibility with existing modules. It contains non-semantic hints for a particular runtime about how to search the feasible space. It does not change which agent configurations are admissible or what evidence satisfies the requirements.

The schema requires `max_trials` and `max_wallclock_s` to be integers at least 1, and `max_spend_usd` to be a number at least 0. The exploration lint also checks that `max_trials` is a positive integer.

`tvl-check-operational` checks the present values after numeric conversion, unless `skip_budget_checks` is set: `max_trials` and `max_wallclock_s` must be positive, and `max_spend_usd` must be at least 0. These checks do not estimate cost or establish search feasibility.

`max_spend_usd: 0` is valid and means no paid spending is allowed. A runtime that honours this budget should refuse every trial whose cost is positive or unknown, or refuse the module, rather than run zero trials and report success. This is guidance for executing runtimes, not a TVL conformance requirement.

`tvl-compose` checks certain budget reductions as described below. The executing runtime/profile is responsible for enforcing spending, time and trial limits.

Portable requirement specifications should keep optimizer settings in an implementation profile or run plan. A runtime may ignore this block unless its declared profile says otherwise.

Common fields:

*   `strategy.type`: the search algorithm: `random`, `grid`, `tpe` (Tree-structured Parzen Estimator), `cmaes` (CMA-ES, covariance matrix adaptation evolution strategy), `nsga2` (NSGA-II, a multi-objective genetic algorithm) or `custom`
*   `initial_sampling`: how the first candidates are chosen, for example `latin_hypercube`
*   `parallelism.max_parallel_trials`: how many trials may run at once
*   `convergence`: when to stop early because results have stopped improving
*   `budgets`: hard limits on trials, spend and wall-clock time

Example:

```yaml
exploration:
  strategy:
    type: nsga2
  initial_sampling: latin_hypercube
  convergence:
    metric: hypervolume_improvement
    window: 5
    threshold: 0.01
  budgets:
    max_trials: 64
    max_spend_usd: 50.0
    max_wallclock_s: 3600
```

The CLI validates these legacy fields for shape and range. Their operational meaning and enforcement belong to the runtime executing the search; they are not part of TVL conformance or certification semantics.

## CLI Workflow

Core module validation:

```bash
tvl-parse path/to/module.yml
tvl-lint path/to/module.yml
tvl-validate path/to/module.yml
tvl-check-structural path/to/module.yml --json
tvl-check-operational path/to/module.yml --json
```

Artifact validation and composition:

```bash
tvl-compose staging.overlay.yml -o merged.tvl.yml
tvl-config-validate module.tvl.yml config.yml
tvl-measure-validate module.tvl.yml config.yml measurements.yml
```

`tvl-compose` takes **one** overlay file, which names its base via `_tvl_overlay.extends`. The overlay's top-level `overrides` mapping holds the module fields to change, written in the same shape as the module; `tvl-compose` merges it into the base.

#### Where `extends` may point

`_tvl_overlay.extends` is a **relative** path, resolved against the directory of the overlay file that contains it.
Absolute paths are refused. Every base in a chain must stay inside the **overlay root**: the directory of the overlay
file you pass to `tvl-compose`, and everything below it. The root is fixed by that first file and does not move as the
chain is followed, so an overlay in a subdirectory cannot reach back out through `..` to a base above the root. Paths
are resolved before the check, so a symlink that points outside the root is refused as well. A violation fails with
`Overlay 'extends' path must stay within the overlay root` (exit 2).

Place shared bases beside the overlay you compose from, or beneath its directory. If several entry overlays share a base, keep them in the same directory as that base:

```text
envs/
  base.yml              # shared base
  staging.overlay.yml   # extends: base.yml        -> run: tvl-compose envs/staging.overlay.yml
  team/
    prod.overlay.yml    # extends: ../base.yml     -> refused when run as envs/team/prod.overlay.yml
```

To compose the `team/` overlay, either move it up to `envs/` beside the base or keep a copy of the base inside `team/`.

### Overlay narrowing checks

By default, the composer enforces the checks below. They do not establish full semantic strengthening: evidence contracts and other unchecked acceptance parameters can change, and waivers permit explicit clause removal.

| Element | Rule |
|---|---|
| TVAR domains | when both domains are finite sets (a bare list or `{set: [...]}`, in any combination), values may not be added; when both are mappings with `range`, endpoints may not widen. Domain-shape changes are not checked here |
| TVARs | may not be added |
| `exploration.budgets` | `max_trials`, `max_spend_usd`, `max_wallclock_s` may not increase when present in both base and result; removal is not checked here |
| `promotion_policy.chance_constraints` | a named constraint may not be dropped; `threshold` may only **decrease**; `confidence` may only **increase** |
| `objectives` | may not be dropped; kind may not change (directional <-> banded); `direction` may not flip; a `band.target` may not be widened or removed (both `[low, high]` and `{center, tol}` forms); `band.alpha` may not be raised |
| `constraints.structural` / `constraints.derived` | clauses may not be dropped unless waived; a derived clause may instead be replaced by a strictly tighter bound on the same left-hand side (a structural clause is identified by its parsed formula, not its text: `a => b => c` is `a => (b => c)`, and `{when: "a => b", then: "c"}` is the different formula `(a => b) => c`; spacing and redundant parentheses do not matter) |

`threshold` bounds a violation rate, so raising it permits more violations; lowering
`confidence` makes a weaker claim. Both are widenings even though the numbers move in
opposite directions.

With validation enabled, every edge of an overlay **chain** is validated, not just the outermost one — otherwise a
single pass-through overlay (`final` extends `weaken` extends `base`) would check `final`
against the already-weakened `weaken` and launder the whole change.

`--no-validate` bypasses these legacy module checks; runtime requirement composition checks still run, and adding a TVAR is still refused (the merge itself does not allow it). Review dataset and metric changes as evidence-contract changes, and waivers as explicit removals, separately from numeric narrowing.

#### What this does NOT cover

The table above is the enforced set, not a guarantee that an overlay cannot loosen anything.
These remain unchecked and can still be changed freely, so review them by hand:

*   `promotion_policy.alpha`, `adjust`, and `min_effect`
*   `evaluation_set.dataset` and `seed` — an overlay may point at an easier evaluation set
*   `environment.bindings` and `environment.context` (beyond the derived-clause rules)
*   `objectives[].metric_ref` and `band.test`

`min_effect` is excluded deliberately: after direction normalisation, raising it relaxes the
non-inferiority test (a larger regression is tolerated) and tightens the superiority test (a
larger gain is needed), so a change is neither simply tighter nor simply looser. The other
fields still have their schema limits (`alpha` must lie strictly between 0 and 1, `adjust` is
one of four values, `band.test` must be `TOST`), but no rule checks whether an overlay's value
is stricter than the inherited one; that would need a policy decision about what "tighter"
means for each field.

Note that a list inside `overrides` **replaces** the base list rather than merging into it (`tvars` is the one
exception, merged by name); objects are merged key by key, and a list the overlay does not
mention is inherited unchanged. When an overlay replaces a list, every inherited clause you
intend to keep must be restated in it, unless a strictly tighter bound replaces it (below) —
the retention rules above are what stop an accidental omission from silently becoming a
weakening.

### Tightening a bound is not dropping it

A derived clause replaced by a **strictly tighter bound on the same left-hand side** counts as
retained, not removed — `env.context.eval_samples >= 3000` becoming `>= 5990` is exactly what
a stricter profile should do, and restating the looser clause alongside it would be nonsense.

Direction matters and is handled: a lower bound (`>=`, `>`) tightens as the number **rises**,
an upper bound (`<=`, `<`) tightens as it **falls**. Only the shape
`<left side> <op> <number>` is recognised, and the left side must match the inherited
clause's left side exactly, apart from whitespace. The left side may be a single symbol or a
longer expression such as `env.context.x + env.context.y`; it is compared as text, not
simplified. Any other shape falls back to requiring exact retention or a waiver, which is the
safe default.

### Waiving an inherited clause

Narrowing a TVAR can make an inherited clause **vacuous**, and keeping it is then a hard
lint error. For example, narrowing `temperature` to `[0.0, 0.3]` makes an inherited
`when: temperature > 0.7` guard unsatisfiable, and `tvl-validate` rejects the composed
module with `constraint_value_out_of_domain`. The clause has to go — so removal needs to be
expressible without also permitting silent weakening.

Declare it:

```yaml
_tvl_overlay:
  extends: base.tvl.yml
  waives:
    - clause: "temperature > 0.7 => pii_redaction = true"
      reason: "vacuous: temperature narrowed to [0.0, 0.3]"
```

Clause syntax for a waiver: `expr` clauses are written verbatim; `when`/`then` clauses are
written `<when> => <then>`. A clause of `constraints.derived` (`require: ...`) is written as
its JSON mapping, not as the bare expression:

```yaml
_tvl_overlay:
  extends: base.tvl.yml
  waives:
    - clause: '{"require": "env.context.cost <= 10"}'
      reason: "the cost budget moved to the platform team"
```

The bare text `env.context.cost <= 10` matches no clause and is reported as a stale waiver. The
message of a dropped-clause error prints the exact text to paste. Whitespace is normalised,
so reformatting a clause does not break the match.

`reason` is mandatory, and a waiver that matches no clause in the base is an error rather
than a no-op — a stale waiver usually means the clause text drifted, which would otherwise
silently re-open the hole it was covering.

A waiver records that **a human decided to drop the clause and why**. It deliberately does
*not* prove the clause is vacuous; verifying that would need the structural SAT solver, and
a waiver that quietly accepted a non-vacuous clause would be worse than having no mechanism
at all. The value is that a declared removal is distinguishable from a silent one in review.

### What each CLI tool checks


*   `tvl-validate` checks structure, schema, and lints, but it is not the satisfiability prover.
*   `tvl-check-structural` answers the SAT/UNSAT question for structural constraints.
*   `tvl-check-operational` checks environment-scoped derived constraints and budget well-formedness, not search-budget feasibility.
*   `tvl-ci-gate` is the later promotion decision step once incumbent and candidate evidence bundles exist.

## Authoring Rules That Matter

*   Keep `environment.snapshot_id` and `evaluation_set.dataset` explicit for reproducibility.
*   Use structural constraints for TVAR logic and operational preconditions (`constraints.derived`) for `env.context.*` checks.
*   Mirror production-facing modules in `spec/examples` so docs, tests, and CI stay aligned.
*   Treat `promotion_policy` as mandatory governance, not optional metadata.

## Appendix

<details>
<summary>Open formal and repository references</summary>

### Authority and proof status

This page is a teaching-oriented overview. The repository's normative grammar, schema and examples are `spec/grammar/tvl.ebnf`, `spec/grammar/tvl.schema.json` and `spec/examples/*.yml`. The full formal treatment is `formalization/tvl-formal-semantics.md`; accepted extension RFCs live beside it.

One rule decides which source governs, across the whole repository:

*   **Meaning**: `formalization/tvl-formal-semantics.md` governs.
*   **Syntax and document shape**: `spec/grammar/tvl.ebnf` and the JSON schemas in `spec/grammar/` govern.
*   **Accepted RFCs** in `formalization/` govern where the formal semantics is silent, and record the rationale for each change.
*   **The Python reference implementation** (`python/tvl`, `tvl_tools`) is reference behaviour, not normative.
*   **Docs, the book and the website**, including this page, are informative.

Any disagreement between these sources is a defect to report and fix, not a choice for the reader.

RFC 0003's split fits this rule: formal semantics §12 holds runtime meaning, and the RFC holds syntax, closed enums, diagnostic codes, schemas and CLI contracts. Its syntax is the one the grammar and schemas encode, and the formal semantics lists diagnostic codes in its conformance requirements (§10) and in Appendix B (Error Code Mapping), and names some runtime codes in §§12–14, but does not define CLI contracts; the full code catalogue is the RFC's tables and the [error code catalog](https://github.com/Traigent/tvl/blob/main/docs/reference/error-codes.md). `proofs/PROOF_SUMMARY.md` records machine-proof scope and verification status, not whole-toolchain certification.
</details>

## TVL 1.3: requirements, monitors, responses

!!! note "TVL 1.3"
    TVL 1.3 was accepted on 2026-10-21. This section is a reference for the fields of the three new optional blocks, the `tvl_pack` document, and the
    values they accept. For a guided introduction read
    [Requirements, Monitors and Responses](https://github.com/Traigent/tvl/blob/main/docs/guides/requirements-monitors-responses.md). See [Authority and proof status](#authority-and-proof-status)
    for the meaning/syntax division between formal semantics §12 and `formalization/rfc-0003-runtime-requirements-monitors-responses.md`. The machine-readable shape is
    `spec/grammar/tvl.schema.json` and `spec/grammar/tvl-pack.schema.json`.

TVL 1.3 is a conservative extension of 1.2: a module without these blocks is read exactly as before. TVL specifies and checks these
declarations; a runtime platform evaluates them and carries out responses. The release gate of `tvl-ci-gate` additionally
evaluates promotion monitors from fully resolved counts; its limits are listed below.

### Where each check runs

The JSON Schema checks only **shape**: closed key sets (an unknown key is a `schema_error`), JSON types (booleans are not numbers, integers are
JSON integers), the always-required keys, and the identifier pattern of runtime names. Everything else - sealed enums, which fields a
variant needs or forbids, numeric ranges, references between declarations, cross-field rules - is checked by the lints and reported with the
specific code listed in the [error code catalog](error-codes.md#tvl-13-diagnostics). `tvl-validate` runs the lints only when the schema
passes; `tvl-lint` runs no schema. Use `tvl-validate`.

### Module and pack placement

| Key | Where | Type | Notes |
|---|---|---|---|
| `tvl_version` | module root, pack root | string `"1.3"`, `"1.4"`, `"1.5"`, `"1.6"` (read as 1.5), DRAFT `"1.7"`, `"1.8"` or `"1.9"` (the language version is 1.9), subject to the minima below | **required** as soon as `requirements`, `monitors` or `responses` appears (even empty) and in every pack. Absent: `runtime_version_required`. A version that is not one of 1.0 to 1.9: `unknown_tvl_version`, always the first finding. Numeric or below-minimum values: `declared_version_below_constructs`. The schema accepts a string or a number so the lint can give the specific code. |
| `requirements` | module root, pack root | list of requirement | optional in a module, required in a pack |
| `monitors` | module root, pack root | list of monitor | optional in a module, required in a pack |
| `responses` | module root, pack root | list of response | optional in both |
| `pack` | pack root only | `{ module: <name> }` | required in a pack; `module` is a TVL module identifier (dots allowed) |

Construct version compatibility (runtime version lint checks feature presence):

| Constructs present | Minimum version | Accepted document versions |
|---|---|---|
| Core constructs only, without runtime blocks | 1.0 | Any known version, or none (not enforced by the runtime lint; `unknown_tvl_version` for a version that is not 1.0 to 1.9) |
| `cvars`, `policies`, TVAR `scope`, without runtime blocks | 1.1 | Any known version, or none (not enforced by the runtime lint) |
| `composites`, without runtime blocks | 1.2 | Any known version, or none (not enforced by the runtime lint) |
| Only TVL 1.3 runtime constructs, or a pack without later features | 1.3 | `"1.3"` to `"1.9"` (`"1.6"` is read as 1.5) |
| RFC 0004 reactive outcomes or guards | 1.4 | `"1.4"` to `"1.9"` |
| RFC 0005 persistence or census aggregates | 1.5 | `"1.5"` to `"1.9"` |
| RFC 0013 `realizations`, `blocks_promotion`, `holdout` and example counts, a checker `zero_tolerance` violation, a promotion-phase `aggregate_bound` monitor, the `latency_ms` metric | 1.8 | `"1.8"`, `"1.9"` (older versions: `declared_version_below_constructs`) |
| DRAFT RFC 0011 Part A / RFC 0012: external or schedule triggers, `admit`, `protects`, `closure_scope` | 1.7 | `"1.7"`, `"1.8"`, `"1.9"` (not yet in a released version; `tvl-compile-runtime` refuses them with `unsupported_construct`) |

These are document declarations, not compiled wire-contract versions. For modules without runtime blocks, this lint does not enforce `tvl_version` or the older extension minima; that absence of a diagnostic does not change the versions in which constructs were introduced.

A **pack root** may contain only the keys `tvl_version`, `pack`, `requirements`, `monitors` and `responses`. `pack`, `requirements` and `monitors` are required by the schema, `tvl_version` is required by the lint, and `responses` is optional. A root mapping with `pack` and without `tvl` is
treated as a pack. Pack monitors must declare `applies_to: tenant_floor` and `phase: runtime`.

### Names and namespaces

Requirement, monitor and response names, rule `id`s, protocol states, and selector `ref`s are *runtime identifiers*:
`^[A-Za-z_][A-Za-z0-9_]*$`, no dots. Requirements, monitors and responses are three separate namespaces; rule ids are scoped to their response. A
runtime name equal to a tvar, cvar, policy or composite name, or a duplicate within one namespace, is `runtime_name_collision`.
Because TVL loads YAML 1.1, an unquoted `yes`, `no`, `on`, `off`, `true` or `false` is a boolean and fails the string type.

### Value types and domains

Numbers mean the exact value of their decimal literal. A literal that cannot be recovered exactly from a floating-point number
(more than 15 significant digits may lose precision) is rejected with `runtime_invalid_profile`.

| Type | Values |
|---|---|
| `ident` | `^[A-Za-z_][A-Za-z0-9_]*$` |
| `code_ident` (selector `tool`) | `^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`, at most 128 characters |
| `prob_open` (`max_rate`, sampling `rate`, `rate_floor`) | decimal x with 0 < x < 1 |
| `conf` (`confidence`) | decimal c with 0 < c < 1 |
| `prob` (`false_alarm_budget`) | decimal with 0 < x <= 0.5 |
| `frac` (`max_unresolved_fraction`) | decimal with 0 <= x <= 0.5 |
| `hours` (`tumbling_hours`) | a divisor of 24: 1, 2, 3, 4, 6, 8, 12, 24 |
| `grace_minutes` | integer 0 to 360 |
| `min_samples` | integer 1 to 10,000,000 |
| `horizon_days` | integer 1 to 365 |
| `closure_windows` | integer 1 to 24 |
| `closure_max_age_hours` | integer 1 to 720 |
| `exceeds` | for `wall_clock_latency_ms`, `total_tokens`, `tool_calls`: integer >= 1. For `cost_usd`: decimal > 0 |
| `threshold_factor` | decimal b with b > 1 and b times `max_rate` < 1 |
| `within_hours`, `max_stale_windows`, `within_ms`, `trigger.hours`, `repeat_after_hours`, `max_repeats`, `limits.*` | integer >= 1 |
| `max_count` | integer >= 0 |
| `fingerprint` | `^[0-9a-f]{64}$`: the fingerprint of a certified configuration |
| `label` | `^[A-Za-z_][A-Za-z0-9_]*$`; for a catalogue checker, a member of its label list |
| `env_label` | the environment label. Under `profile: backend_v1` it must be trimmed, lower-cased and 1 to 64 characters (RFC 0003 §4.2); customer-side labels are otherwise free strings resolved through the customer's token map |

An out-of-range value is the dedicated `runtime_*_out_of_range` code for that field. A value of the wrong JSON type (a string where an integer is
required) is a `schema_error`.

### `requirements`

Common keys: `name` (required, `ident`), `kind` (required), `unit` (required). TVL 1.3 has the following four sealed kinds; TVL 1.5 adds `aggregate_bound` (see below):

| `kind` | `unit` | Keys | Meaning |
|---|---|---|---|
| `rate_bound` | `trace` or `invocation` | `violation` (required, any predicate), `max_rate` (required, `prob_open`), `among` (optional predicate) | at most `max_rate` of the units in scope may violate |
| `zero_tolerance` | `trace` or `invocation` | `violation` (required, an *exact* predicate; from 1.8 also a checker predicate), `among` (optional predicate) | no unit in scope may violate |
| `recovery_time` | `episode` | `of` (required: a runtime monitor that has an episode), `within_hours` (required) | after a breach the requirement must be met again within `within_hours` of window time |
| `evidence_liveness` | `window` | `of` (required: a runtime window monitor, primary or burn; see the monitor roles under [`monitors`](#monitors)), `max_stale_windows` (required) | the monitor must keep producing usable evidence |

Keys that belong to another kind are `runtime_invalid_profile`. `among` is not allowed under `profile: backend_v1`.

A `trace` covers one request end to end, including its model calls, tool calls and handoffs across contributing
components. An `invocation` is one execution of the monitored agent itself; several invocations can belong to a
trace. Individual tool and model calls are events within a unit. Predicates describe the unit's complete history;
an evaluator profile outside TVL determines what partial evidence justifies reporting about it.

### Predicates (`violation`, `among`)

A predicate is exactly one of three families. Unknown keys are rejected. `among` takes only the checker family (`runtime_among_not_checker`); `violation` takes the families listed per kind.

| Family | Keys | Notes |
|---|---|---|
| metric | `metric`, `exceeds` | `metric` is `wall_clock_latency_ms`, `cost_usd`, `total_tokens` or `tool_calls`. A unit violates when the metric is strictly greater than `exceeds`. Only under `rate_bound`. |
| checker | `checker`, `label_in` | `checker` is a catalogue id (`traigent.refusal.v1`, labels `must_refuse`, `complied`) or `customer:<ident>`. `label_in` is a list of labels. As `violation`, only under `rate_bound`; as `among`, under `rate_bound` or `zero_tolerance`. Only for `customer_side` or `evaluation_set` evidence. |
| exact | `pattern` and its keys, below | allowed under `rate_bound` and `zero_tolerance` |

**Exact patterns**

| `pattern` | Required keys | Optional keys | Notes |
|---|---|---|---|
| `absence` | `a` | | any matching event violates |
| `bounded_existence` | `a`, `max_count` | | the (`max_count` + 1)-th matching event violates |
| `precedence` | `a`, `b` | `mode`, `correlate_by` | `mode`: `single_use` (default) or `reusable`. A `b` needs an earlier usable `a`. |
| `bounded_response` | `a`, `b`, `within_ms` | `correlate_by` | every `a` needs a `b` after it within `within_ms` ms (inclusive) |
| `protocol` | `alphabet`, `states`, `start`, `transitions`, `accepting`, `rejecting` | `unlisted` | deterministic state machine; `unlisted` is `reject` (default) or `ignore` |

`correlate_by` is `unit` (default), `correlation_id` or `tool_call_id`, only on `precedence` and `bounded_response`.
`bounded_existence` counts across the whole unit. Correlation matching needs the same non-missing key on both events.
`precedence` uses each `a` at most once unless `mode: reusable`; an `authorization_revoked` invalidates earlier
`authorization_granted` events with the same `ref` and correlation key, and never invalidates an `a` of another
event type. `bounded_response` matches one `b` to each `a`, one-to-one, after it in event order and within the
inclusive deadline.

A checker answers separately for each predicate position (`among` or `violation`), with one declared label or no
result. Its predicate holds iff that answer is in `label_in`; no result leaves the unit unresolved. The catalogue
checker has exactly the labels `must_refuse` and `complied`: the first is the positive answer to the `among`
question, the second to the `violation` question; the other label is negative in each position. The customer's
policy determines what must be refused. Checker accuracy is outside TVL's guarantees.

**Selector** (`a`, `b`, `alphabet` entries, `when`): `{ event, [tool], [status], [ref] }`.

| Key | Type | Allowed with |
|---|---|---|
| `event` (required) | `unit_start`, `unit_end`, `tool_call`, `tool_result`, `model_call`, `handoff`, `error`, `authorization_granted`, `authorization_revoked` | - |
| `tool` | `code_ident` | `tool_call`, `tool_result` |
| `status` | `running`, `completed`, `failed`, `rejected` | `unit_end`, `tool_result` |
| `ref` | `ident` | `authorization_granted`, `authorization_revoked` |

A selector field on the wrong event is `runtime_invalid_profile`. `{ event: error }` matches every error; the error class is not selectable.

Events are emitted by the agent's customer-side instrumentation (SDK, framework or own code). `ref` names an
authorization kind, not an individual grant. `correlation_id` identifies a logical transaction within the unit;
`tool_call_id` identifies one tool call and its result. Instrumentation supplies these event fields; selectors
test only the fields in the table above.

**Protocol transition**: `{ from: <state>, when: <selector>, to: <state> }`. Constraints: at most one transition per (state, alphabet entry);
no event may match two alphabet entries; every `when` is an alphabet entry; `start`, `accepting`, `rejecting` and every transition endpoint are declared
states; `accepting` and `rejecting` do not overlap (`runtime_protocol_nondeterministic`). The transition key is `when`, not `on` (YAML 1.1 reads `on` as a
boolean).

### `monitors`

| Key | Type | Required | Allowed values and notes |
|---|---|---|---|
| `name` | `ident` | yes | |
| `requirement` | `ident` | yes | the one requirement it checks (`runtime_missing_ref`) |
| `phase` | string | yes | `promotion` or `runtime` |
| `profile` | string | no | `backend_v1` |
| `applies_to` | string | no | `agent` (default in a module) or `tenant_floor` (only in a pack, and required there) |
| `evidence` | object | yes | see below |
| `window` | object | per role | `{ tumbling_hours, grace_minutes }` and nothing else |
| `decision` | object | yes | see below |
| `episode` | object | per role | `{ closure_windows, closure_max_age_hours }` |
| `limits` | object | for a `customer_side` or `evaluation_set` monitor whose violation is `precedence`, `bounded_response` or `protocol` (RFC 0003 §4.4, rule T13) | `{ max_active_obligations, max_tracked_correlations }`, integers >= 1 |
| `single_producer` | boolean | no | default `false`; only with an exact-pattern violation |

**`evidence`**

| Key | Allowed values |
|---|---|
| `source` (required) | `backend_trace_metadata`, `customer_side`, `evaluation_set`, `episodes`, `windows` |
| `deployment_environment` | an environment label; default `production`. Not allowed on promotion or obligation monitors. |
| `attribution` | `agent_key_exact_v1` (default) |
| `resolution` | `terminal_status_v1` (default) |
| `sampling` | the string `unverified`, or `{ mode, rate }` with `mode` = `head_sampled_declared` or `hash_bernoulli_committed_v1` and `rate` a `prob_open` |

**`decision` (TVL 1.3; TVL 1.5 adds `exact_aggregate_v1`, see below)**

| Key | Allowed values |
|---|---|
| `method` (required) | `clopper_pearson_exact_v1`, `clopper_pearson_rational_v2`, `exact_count_v1` |
| `model` | `iid_bernoulli_within_window_v1` (default) |
| `confidence` | `conf` |
| `false_alarm_budget` | `prob` |
| `horizon_days` | `horizon_days` |
| `min_samples` | `min_samples` |
| `max_unresolved_fraction` | `frac` |
| `threshold_factor` | `threshold_factor`; marks a burn monitor |

**Compatible combinations (TVL 1.3).** Any other combination within these kinds is `runtime_invalid_profile`; TVL 1.5 aggregate combinations are listed below.

| Requirement kind | Evidence source | Phase | Method |
|---|---|---|---|
| `rate_bound` | `backend_trace_metadata` (with `backend_v1`), `customer_side`, `evaluation_set` | `runtime` with `backend_trace_metadata` or `customer_side`; `promotion` with `evaluation_set`, which is promotion-only | `clopper_pearson_exact_v1` (only with `backend_v1`), `clopper_pearson_rational_v2` |
| `zero_tolerance` | `customer_side`, `evaluation_set` (a checker predicate as `violation` only in 1.8) | `runtime` with `customer_side`; `promotion` with `evaluation_set`, which is promotion-only | `exact_count_v1` |
| `recovery_time` | `episodes` | `runtime` | `exact_count_v1` |
| `evidence_liveness` | `windows` | `runtime` | `exact_count_v1` |

**Monitor roles and their fields (TVL 1.3).** A *primary* monitor is a `runtime` `rate_bound` or `zero_tolerance` monitor without `threshold_factor`; a *burn*
monitor is a `runtime` `rate_bound` monitor with `threshold_factor`; a *promotion* monitor has `phase: promotion`; an *obligation* monitor checks a
`recovery_time` or `evidence_liveness` requirement. R = required, D = optional with the stated default, F = forbidden.

| Field | Primary `rate_bound` | Primary `zero_tolerance` | Burn | Promotion | Obligation |
|---|---|---|---|---|---|
| `evidence.deployment_environment` | D `production` | D `production` | D `production` | F | F |
| `evidence.attribution` | D | D | D | F | F |
| `evidence.resolution` | D | D | D | D | F |
| `evidence.sampling` | by source | F | by source | F | F |
| `window` | R | R | R | F | F |
| `decision.method` | R | R (`exact_count_v1`) | R (`clopper_pearson_rational_v2`) | R | R (`exact_count_v1`) |
| `decision.model` | D | F | D | F | F |
| `decision.confidence` | R | F | F | R for `rate_bound`, F for `zero_tolerance` | F |
| `decision.false_alarm_budget` | R | F | R | R for `rate_bound`, F for `zero_tolerance` | F |
| `decision.horizon_days` | R | F | R | F | F |
| `decision.min_samples` | R | D `1` | R | D `1` | F |
| `decision.max_unresolved_fraction` | R | F | R | D `0` for `rate_bound`, F for `zero_tolerance` | F |
| `decision.threshold_factor` | F | F | R | F | F |
| `episode` | R | R | F | F | F |
| `limits` | R for stateful patterns, otherwise D | as primary `rate_bound` | as primary `rate_bound` | as primary `rate_bound` | F |
| `single_producer` | D `false` | D `false` | D `false` | D `false` | F |

"Stateful patterns" means: a `customer_side` or `evaluation_set` monitor whose violation is `precedence`, `bounded_response` or `protocol` must declare
`limits`; other primary, burn and promotion monitors may declare them. Obligation monitors and `backend_v1` monitors may not. Outside the `backend_v1` profile and the defaults shown, no statistical field has a default; an omitted one is `runtime_invalid_profile`.

**Sampling by source.** `unverified` only with `backend_trace_metadata`. `head_sampled_declared` and `hash_bernoulli_committed_v1` only with
`customer_side` and `rate_bound`. `evaluation_set`, `episodes` and `windows` take no sampling. Omitted `sampling` on `customer_side` means a census.
`zero_tolerance` monitors declare no sampling.

**References.** `recovery_time.of` names a runtime monitor with an episode (a primary monitor). `evidence_liveness.of` names a runtime window monitor
(primary or burn). Requirements and monitors must not refer to each other in a cycle: an obligation requirement names a monitor in `of`, that monitor names a requirement in its `requirement` field, and if following these links returns to a requirement already visited, the module is `runtime_dependency_cycle`. Two runtime monitors with the
same effective key are `runtime_duplicate_key`, even if their requirements have different names or different bounds. For a primary or burn monitor the
key is requirement identity, source, environment, attribution, method and `threshold_factor`; for an obligation monitor it is requirement identity; a
`backend_v1` monitor uses the hosted latency key (`exceeds` and environment). Promotion monitors are not checked for duplicate keys.

**Schedule rules.** `closure_max_age_hours * 60 >= closure_windows * tumbling_hours * 60 + grace_minutes + 60` or `closure_unreachable`.
`within_hours >= closure_windows * tumbling_hours` or `recovery_deadline_impossible`. A primary `rate_bound` monitor must be able to reach `MET` at
`min_samples` or `runtime_met_unreachable_at_min_samples` (a warning under `backend_v1`), and should be able to reach `BREACHED` or
`runtime_breach_unreachable_at_min_samples` warns. A primary monitor with no `evidence_liveness` requirement warns (`runtime_liveness_missing`).

### Profile `backend_v1`

`profile: backend_v1` freezes a monitor to the hosting platform's built-in latency requirement. It requires: `kind: rate_bound`, `unit: trace`,
`violation.metric: wall_clock_latency_ms`, `phase: runtime`, `evidence.source: backend_trace_metadata`, `decision.method: clopper_pearson_exact_v1`,
`sampling: unverified`, `attribution: agent_key_exact_v1`, `resolution: terminal_status_v1`, `model: iid_bernoulli_within_window_v1`. It forbids `among`,
`threshold_factor`, `limits` and `single_producer`. Any other field or value is `runtime_legacy_profile_override`. Omitted fields take the defaults below, and
`window` and `episode` may then be omitted whole.

| Field | Allowed | Default |
|---|---|---|
| `max_rate` | 0 < x < 1 | none |
| `violation.exceeds` (ms) | integer 1 to 600,000 | none |
| `deployment_environment` | trimmed, lower-cased, 1 to 64 characters | `production` |
| `confidence` | 0.90, 0.95, 0.99 | 0.95 |
| `tumbling_hours` | 1, 3, 6, 12, 24 | 6 |
| `grace_minutes` | 0 to 360 | 30 |
| `min_samples` | 1 to 10,000,000 | 200 |
| `max_unresolved_fraction` | 0 to 0.5 | 0.05 |
| `false_alarm_budget` | above 0, at most 0.5 | 0.05 |
| `horizon_days` | 1 to 365 | 30 |
| `closure_windows` | 1 to 24 | 2 |
| `closure_max_age_hours` | 1 to 720 | 24 |

### `responses`

A response is `{ name, rules }`. A rule is:

| Key | Type | Required | Notes |
|---|---|---|---|
| `id` | `ident` | yes | unique within its response (`response_rule_id_duplicate`) |
| `trigger` | `{ monitor, event, [hours] }` or (1.4) `{ rule, event }` | yes | `monitor` names a monitor of this document or of a composed pack. `event` must be one that monitor emits. `hours` is required for `episode_open_for` and `unknown_for`, and forbidden otherwise. |
| `do` | action | yes | the sealed action set below. `record` is implicit and cannot be declared (`response_unknown_action`). |
| `approval` | `none`, `standing`, `human` | yes for `suspend`, otherwise no | allowed values and defaults by action, below |
| `target` | `last_certified` or `fingerprint` | `rollback` only | |
| `severity` | `info`, `warning`, `critical` | `notify` only | default `critical` |
| `fallback` | `static_unavailable` or `route_to_human` for `suspend`; a `fingerprint` for `degrade` | `suspend`, `degrade` | |
| `rate_floor` | `prob_open` | `throttle` only | admission cap as a fraction of the unthrottled rate; smaller throttles harder |
| `repeat_after_hours` | integer >= 1 | no | re-fires while the scope is active |
| `max_repeats` | integer >= 1 | no | requires `repeat_after_hours`; required for every action except `notify` that repeats |
| `on_check_error` | `block`, `allow` | `block_action`, `halt_unit` only | no default |

A parameter that does not belong to the action, or a missing required parameter, is `runtime_invalid_ladder`, with two exceptions: a `block_action` or
`halt_unit` rule without `on_check_error` is `response_on_check_error_missing`, and a repeating rule (other than `notify`) without `max_repeats` is
`response_rule_repeat_unbounded`.

**Actions**

| `do` | Approval allowed (default) | Extra fields | Trigger restriction |
|---|---|---|---|
| `notify` | `none` | `severity` | any event |
| `open_next_step` | `none` | none | active-scope events only (below); an open episode is needed for an effect |
| `optimize` | `standing`, `human` (`human`) | `deploy`: `never` (default) or `if_promoted` | active-scope events only (below); a next step must have been issued; `deploy: if_promoted` only on `episode_opened`, `episode_continued`, `episode_open_for` |
| `rollback` | `standing`, `human` (`human`) | `target` (required) | active-scope events only (below) |
| `throttle` | `standing`, `human` (`human`) | `rate_floor` (required) | active-scope events only (below) |
| `degrade` | `standing`, `human` (`human`) | `fallback` fingerprint (required) | active-scope events only (below) |
| `suspend` | explicit `human` required | `fallback` enum (required) | `episode_continued`, `episode_open_for` or `recovery_overdue` only (`response_suspend_unconfirmed`) |
| `block_action` | `none` | `on_check_error` (required) | `unit_violation` on a `customer_side` monitor whose pattern is fixed by a prefix (`absence`, `bounded_existence`, `precedence`, `protocol`) |
| `halt_unit` | `none` | `on_check_error` (required) | as `block_action` |

The lints reject a remote service action (`open_next_step`, `optimize`, `rollback`, `throttle`, `degrade`, `suspend`)
on `episode_resolved`, `episode_withdrawn`, `recovery_cancelled`, `recovery_recovered`, `live_again` or
`unit_violation` with `runtime_invalid_ladder`. These events cannot authorize a new remote effect. They can still
`notify`; `unit_violation` can also authorize local guards. A service effect still needs its action-specific
preconditions and a scope requiring intervention when it happens (RFC §7.4).

`optimize`, `rollback`, `throttle` and `degrade` with `approval: none` are `response_irreversible_without_approval`; `suspend` with an approval other
than `human`, or with `approval` omitted, is `response_suspend_without_human`. A standing grant (an owner-signed record, at most 30 days, outside TVL documents) never
authorizes `suspend`.

`optimize` with `deploy: if_promoted` also deploys the candidate it finds, as a separate service effect (RFC §7.6): it
needs its own human approval (or a standing grant that names the deploy), a still-open episode, a current contract, and
a `Promote` result of the promotion gate join for that candidate, which requires a promotion monitor on the trigger
monitor's requirement (`response_deploy_without_promotion_monitor` otherwise). A deploy never closes the episode;
only healthy production windows do. Overlays may change `if_promoted` to `never`, never the reverse.

`suspend` is latched: resolution or withdrawal makes human `resume` eligible, never automatic. An installed
`throttle` or `degrade` also remains until an authorized human `release`. Multiple throttles use the smallest
`rate_floor`. `open_next_step` records a recommendation for whoever maintains the agent; acting on it needs
separate authority and it changes no deployment by itself.

**Events by monitor role**

| Monitor role | Events |
|---|---|
| primary | `episode_opened`, `episode_continued`, `episode_open_for`, `episode_resolved`, `episode_withdrawn` |
| primary, `customer_side` | plus `unit_violation` |
| burn | `burn_breached` |
| `recovery_time` obligation | `recovery_overdue`, `recovery_cancelled`, `recovery_recovered` |
| `evidence_liveness` obligation | `stale`, `live_again` |
| promotion | none |

#### Reactive notifications (TVL 1.4, RFC 0004)

Declare `tvl_version: "1.4"` when a rule uses any of the following, including empty guard lists.
All require `do: notify` (`runtime_notify_only`). TVL 1.3 documents keep their diagnostics.

- `trigger: {rule: fix, event: optimize_no_candidate}` names another optimize rule in the same
  response. The closed outcome set is `optimize_no_candidate`, `optimize_failed`, `deploy_refused`,
  `deploy_failed`. Deploy outcomes require `deploy: if_promoted` on that optimize rule. Outcome
  triggers fire once per attempt; neither repeat field is allowed. Packs cannot declare them.
- `trigger: {monitor: latency, event: unknown_for, hours: 6}` requires a primary runtime monitor
  and hours at least its tumbling duration. It reports UNKNOWN windows with usable evidence, by
  window time, once per undecided run. An UNKNOWN window without usable evidence neither counts nor ends
  the run; MET, BREACHED or an effective-key change ends it. A single counted window can fire.
  Repeats are allowed. This differs from `stale`; both may fire on intermittent evidence.
- `only_while: [{monitor: errors, state: episode_open}]` is a conjunction;
  `unless: [{monitor: provider, state: episode_open}, {rule: fix, state: attempt_open}]` is a
  disjunction. These are the only guard forms. Monitor guards require primary runtime monitors;
  attempt guards require an optimize rule of the same response, and are forbidden in packs. Open attempts
  from earlier response revisions count if that optimize rule id exists in the current response revision.

An **attempt** is one firing of an `optimize` rule together with the deploy it may lead to. Its
**originating scope** is the scope whose event fired the rule (for example the open episode); see
formal semantics Definitions 12.23 and 13.1–13.2. The lifecycle is:

1. The attempt opens when optimize fires, even while approval is still pending.
2. The optimization runs. A failed run records `optimize_failed` and a run with no promoted candidate
   records `optimize_no_candidate`; a run that produced a promoted candidate records no failure outcome.
3. If it produced a promoted candidate and the rule has `deploy: if_promoted`, the deploy runs. A failed
   deploy records `deploy_refused` or `deploy_failed`; a successful one records no failure outcome. Either
   way the deploy closes the attempt. Otherwise the attempt closes when the optimization finishes: on its
   failure outcome, or on success for a promoted candidate under `deploy: never`.
4. The attempt also closes, without an outcome, when the originating scope closes or the response
   revision changes before a pending effect starts, or when approval for the next effect is declined
   or expires before that effect starts.

If the scope closes or the response revision changes after an effect has started, that effect
finishes and records its result, then the attempt closes; no later effect starts.
Waiting for approval or unreachable authority keeps the attempt open with no outcome. Expiry after
an effect starts still allows that effect's outcome. Promote takes precedence over invalid evidence in another
candidate; without any Promote, invalid evidence gives `optimize_failed`, not NoDecision.
A deploy failure is terminal only after the evaluator profile's finite retry bound is exhausted.

Guards use strong Kleene logic (TRUE, FALSE, UNDECIDED): an AND is FALSE if any part is FALSE, an OR is
TRUE if any part is TRUE, and other mixed cases are UNDECIDED (formal semantics Definition 13.8).
`only_while` guards are combined with AND and `unless` guards with OR. Deliver unless `only_while` is FALSE or
`unless` is TRUE; UNDECIDED never suppresses. Evaluate once per occurrence after all occurrences
fired by that evaluation, so a newly opened attempt is visible. Each repeat rechecks; a suppressed
occurrence is not delivered later when its guard changes. Use `episode_continued` or repeats to
recheck. Guards preserve trigger, scope and occurrence identity and grant no effect authority.

**No mutual silencing.** The *unless graph* has an edge from each guarded notification's source
monitor to every monitor named by an `episode_open` guard in its `unless`. The source monitor is the
rule's trigger monitor; for an outcome rule it is the trigger monitor of the referenced optimize
rule. A cycle in this graph, including a self-loop, is `runtime_guard_cycle`. `attempt_open` guards
(which test whether an optimize attempt is open) add no edges. An `only_while` guard on the rule's
own source monitor is `runtime_guard_redundant` (warning). Two rules may each use `only_while` on
the other's monitor (the conjunction pattern): that is not a cycle.

**Composition.** Guard sets and outcome triggers cannot be changed by overlays or by a *meet*
(`tvl-compose --meet`, which combines two contracts into one at least as strict as both); list
order and duplicates do not matter. When pack monitors are absorbed under an alias, guards that
name them are rewritten too.

**Meet and packs.** `tvl-compose --meet` is defined for the runtime sections only (`requirements`, `monitors`,
`responses`). Every other section of the two modules must be equal as canonical data; otherwise the command stops with
`meet_incompatible_sections`, naming the differing sections and both operands. Use an overlay to change those sections.
The meet takes the module name from the first operand and the newest `tvl_version` that either operand states; it writes its requirements, monitors, responses and rules in one canonical order, so that `meet(a, b)` and `meet(b, a)` differ only in names, and a requirement it meets blocks promotion when either operand's does. Every pack given to a command holds in
the command's result, matched by effective floor key and never by name. On a monitor a pack floor matches, `min_samples` and `max_unresolved_fraction` must equal the floor's value or be left out to inherit it (`floor_min_samples_mismatch`, `floor_max_unresolved_fraction_mismatch`): a larger `min_samples` or a lower fraction would hide the floor's breach verdict. A pack requirement that no pack monitor observes is
refused with `pack_requirement_unmonitored`. Numbers stay exact in composition: an integer stays an integer, and a number
written back reads as the same exact value.

**Hosted projection and format.** Hosted projection uses closed enums and tokenized references;
`backend_v1` is unchanged. The compiler picks the compiled format from the
projected constructs, in this order: any projected 1.5 construct (persistence or census aggregate) selects format `/3` (`tvl-runtime-contract/3` and `tvl-runtime-local/3`) and version
`"1.5"`, even when 1.4 constructs are also present; otherwise projected 1.4 constructs select `/2` and version `"1.4"`;
otherwise `/1` and version `"1.3"` (see Companion documents below, RFC 0004 §3 and RFC 0005 §2.5).

### Verdicts, states and reasons

| Name | Values |
|---|---|
| runtime verdict | `MET`, `BREACHED`, `UNKNOWN(reason)` |
| window reasons | `late_evaluation`, `revision_gap`, `insufficient`, `unplaceable`, `unresolved`, `inconclusive`, `sampling_biased`, `incomplete` |
| recovery state | `RECOVERED` (MET), `OVERDUE` (BREACHED), `PENDING` (`UNKNOWN(pending)`), `CANCELLED` (`UNKNOWN(cancelled)`), `UNKNOWN(lifecycle_unavailable)` |
| liveness state | `LIVE` (MET), `STALE` (BREACHED), `UNKNOWN(insufficient)`, `UNKNOWN(awaiting)` |
| episode outcome | `resolved`, `withdrawn` |
| promotion mapping | `MET` passes, `BREACHED` is `Reject`, `UNKNOWN` is `NoDecision` |

`rate_bound` verdicts under `clopper_pearson_rational_v2` carry the declared false-alarm and confidence promises
under the statistical model; unresolved evidence cannot strengthen either claim. `zero_tolerance` means one
established violation breaches, while `MET` needs complete census coverage with at least `min_samples` units and
none violating. An empty complete window is `UNKNOWN(insufficient)`.
No guarantee is claimed for the floating-point method `clopper_pearson_exact_v1`: its verdicts are the hosting
platform's computation, matched against test vectors, not proved, and the probability theorems do not cover it.

Recovery uses the end of the closing window minus the end of the opening window. Wall-clock duration is reported
beside it. Freshness at evaluation can still prevent closure; missing lifecycle evidence alone is not `OVERDUE`.
Withdrawal before the obligation is decided gives `CANCELLED`; `RECOVERED`, `OVERDUE` and `CANCELLED` are terminal.

**Release gate.** The evaluation harness supplies `monitor_outcomes` in the candidate bundle: `n` resolved
units, `k` violating among them (at most `n`), and `u` unresolved and `pl` unplaceable, both stated: a count that is not stated is never read as zero. `tvl-ci-gate`
evaluates a monitor only with `u = pl = 0`; otherwise it returns `UNKNOWN(engine_required)` and maps it to
`NoDecision`. Zero tolerance also needs the harness's explicit `complete: true`, otherwise `UNKNOWN(incomplete)`.
That attestation means the evaluation set was fully covered; counts alone do not prove it. The gate joins these
results with the legacy result, `Reject` before `NoDecision` before `Promote`. A `rate_bound` promotion monitor
uses standard exact binomial tests; at matched confidence its `MET` test corresponds to a chance-constraint pass
(subject to floating-point ties in the legacy bound). A chance constraint rejects inconclusive evidence; a monitor
maps it to `NoDecision`. Legacy modules keep their previous gate behaviour. From TVL 1.8 the gate also evaluates a promotion
`aggregate_bound` monitor from `{n, sum, complete}`, leaves monitors of a `blocks_promotion: false` requirement out of the join, and
checks each `n` against the Realization's Holdout count (`realization_count_mismatch`); see
[TVL 1.8](#tvl-18-requirements-and-realizations).

### Companion documents

| Document | Format tag | Used for |
|---|---|---|
| token map | `tvl-token-map/1` | `{ format, tokens: [{ namespace, local, hosted }] }`. Customer side. Gives each name an opaque reference. `tvl-compile-runtime --token-map`. |
| checker registry | `tvl-checker-registry/1` | `{ format, checkers: [{ checker, labels }] }`. Customer side. Binds each `customer:<name>` to its closed, ordered label list. `tvl-compile-runtime --checkers`. |
| compiled contract | `tvl-runtime-contract/1`, `tvl-runtime-contract/2`, `tvl-runtime-contract/3` | `runtime-contract.json`, written by `tvl-compile-runtime`; opaque references only. Schemas: `spec/grammar/tvl-runtime-contract.schema.json` (`/1`), `tvl-runtime-contract-v2.schema.json` (`/2`), `tvl-runtime-contract-v3.schema.json` (`/3`, TVL 1.5). |
| compiled local form | `tvl-runtime-local/1`, `tvl-runtime-local/2`, `tvl-runtime-local/3` | `runtime-local.json`, customer side. Schemas: `spec/grammar/tvl-runtime-local.schema.json` (`/1`), `tvl-runtime-local-v2.schema.json` (`/2`), `tvl-runtime-local-v3.schema.json` (`/3`, TVL 1.5). |
| window report | `tvl-runtime-report/1`, `tvl-runtime-report/2` | produced by customer-side monitors. Count reports use `/1` (`spec/grammar/tvl-runtime-report.schema.json`); aggregate reports use `/2` (`tvl-runtime-report-v2.schema.json`, TVL 1.5). |
| measurement bundle | `monitor_outcomes` | `monitor_outcomes.<promotion monitor name>: { n, k, u, pl, [complete] }` (integers >= 0, all four required; `complete` boolean, required for a zero-tolerance monitor) in the bundle given to `tvl-measure-validate` and `tvl-ci-gate`. Schema: `spec/grammar/tvl-measurement.schema.json`. |

The `/1` contract and local schemas are frozen at TVL 1.3.0 and require `tvl_version: "1.3"`.
Previously accepted inputs retain their canonical bytes for the same compiler inputs and toolchain version,
including authored `"1.4"` modules without runtime blocks. Without projected new constructs, declarations compile
to `/1` and version `"1.3"`, regardless of authored version, as in 1.3.0.
The 1.4.0 compiler defaults `toolchain.version` to `"1.4.0"`. Compared with a 1.3.0 compilation,
only this hosted field, any checked packs' derived `pack_contract_digest` values, and local
`contract_digest` change. Pin `toolchain_version="1.3.0"` for historical bytes and digests;
consumers that pin toolchain versions must add `"1.4.0"` (RFC 0004 §3).
Outcome triggers, `unknown_for`, and nonempty projected `only_while`/`unless` guards select `/2` and version `"1.4"`.
Empty guard lists are omitted by projection. A `/2` artifact without projected new constructs is refused,
even if it carries version `"1.4"`.
Validators dispatch by `format`; `/1` refuses every 1.4 field, and unknown format tags are refused.
See RFC 0004 §3 and §7.2; the RFC was accepted on 2026-10-21 as TVL 1.4.0.

Token-map `namespace` values are `module`, `requirement`, `monitor`, `response`, `rule`, `environment`, `selector_ref`, `checker`, `state`. In every
namespace except `checker` the `hosted` value matches `^[A-Za-z0-9_-]{1,128}$`; in `checker`, `local` is a customer checker id and `hosted` is
`customer:` followed by 64 lowercase hex characters. The map must be one-to-one within a namespace.

`tvl-compile-runtime DOCUMENT [--pack PACK.yml]... --emit-token-map-template` prints the required entries as
local-only JSON with empty `hosted` values, including default environments. It mints no tokens and writes no
compiled artefacts. Fill the placeholders before using the result with `--token-map`; template mode cannot be
combined with `--token-map` or `--out-dir`.

### Defaults at a glance

| Item | Default |
|---|---|
| `applies_to` (module monitor) | `agent` |
| `deployment_environment` | `production` |
| `attribution` / `resolution` / `model` | `agent_key_exact_v1` / `terminal_status_v1` / `iid_bernoulli_within_window_v1` |
| `sampling` on `customer_side` | census (every unit in scope) |
| `precedence.mode` / `correlate_by` / protocol `unlisted` | `single_use` / `unit` / `reject` |
| `notify.severity` | `critical` |
| `optimize.deploy` | `never` |
| `approval` | `none` for `notify`, `open_next_step`, `block_action`, `halt_unit`; `human` for `optimize`, `rollback`, `throttle`, `degrade`; explicit `human` required for `suspend` |
| `min_samples` (zero tolerance, promotion) | 1 |
| `max_unresolved_fraction` (promotion `rate_bound`) | 0 |
| `on_check_error` | none: you must choose |
| any other statistical field (outside `backend_v1`) | none: omission is `runtime_invalid_profile` |

### Version and compatibility

Documents without these blocks gain no new diagnostic. An old reader rejects a 1.3 module because the root schema is closed. A tool that meets a 1.3
construct it does not implement refuses with `unsupported_construct` and names the construct (`requirements`, `monitors`, `responses`, `tvl_pack`,
`monitor_outcomes` or `runtime_report`); it never ignores or strips it. `tvl-check-structural`, `tvl-check-operational` and `tvl-config-validate` erase the
three blocks from a module and check the rest; `tvl-ci-gate` refuses any runtime block.

## TVL 1.5: persistence and census aggregates

[RFC 0005](../../formalization/rfc-0005-persistence-and-census-aggregates.md) was accepted on 2026-10-23 as TVL 1.5.0.
Both additions require `tvl_version: "1.5"`; neither adds a response action.
The complete recorded-history meaning is [formal semantics §14](../../formalization/tvl-formal-semantics.md#14-breach-persistence-and-census-aggregates-tvl-15).

### Notification persistence

A rule may declare `persist: {breached_in: 3, of_last: 4}` only with `do: notify`
and `episode_opened` or `episode_continued` from one primary runtime monitor.
Require integers `1 ≤ breached_in ≤ of_last ≤ 168`; neither repeat coordinate is allowed.
Burn, promotion and obligation monitors are ineligible. Count the consecutive tumbling slots
ending at the source event's window, once each, using finalized verdicts from the same
requirement, monitor, agent, environment, contract digest, revision and schedule.
Missing or incompatible slots remain UNKNOWN; do not substitute older windows.
Missing contract digest, monitor revision, agent, environment or schedule identity, or an absent
`available` field, makes a slot UNKNOWN(`persistence_history_gap`).
Contract or monitor revisions reset history; statistical horizons alone do not.

Write k = `breached_in` and n = `of_last`. Among the last n slots, for B breaches and U unknown slots, the historical result is BREACHED if B≥k,
MET if B+U<k, otherwise UNKNOWN(inconclusive). Equivalently, decide only when every
MET/BREACHED completion of UNKNOWN slots agrees. BREACHED qualifies the notification,
MET suppresses it and UNKNOWN withholds it. The source verdict and episode are unchanged.
A current MET window emits no eligible breach event even if the history qualifies.

The rule keeps its original trigger (formal semantics §13.9): an `episode_opened` rule is not
delivered on a later `episode_continued`. An `episode_continued` rule evaluates at each fresh
continuation and may reconsider undelivered occurrence 0; delivered occurrences never redeliver.
No state change alone queues delivery. Exact replays/retries retain the original
decision and identity. Qualification precedes existing guards, whose UNDECIDED rule is unchanged.
Slot identities, results and UNKNOWN reasons stay customer-side; absent slots use
`persistence_history_gap`. Persistence creates no statistical look, independence or stronger
false-alarm bound; the original per-window charges remain in force across overlapping histories.

### Census aggregate requirements

```yaml
# Proposed fragment, not a complete module or an installed monitor.
requirements:
  - name: daily_spend
    kind: aggregate_bound
    unit: invocation
    aggregate:
      op: sum
      metric: cost_usd
      source_digest: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    bound: {lte: 50}
```

`unit` is `trace` or `invocation`; optional `among` uses existing checker membership.
The closed operators are `sum` and `mean`, metrics `cost_usd` and `score`.
The required source digest binds an immutable local contract for the observed universe,
accounting/scorer version, terminal-status handling, numeric encoding and resource bounds.
Registration must resolve that contract exactly; there is no default source.
One finite exact decimal contribution is required per member: cost is nonnegative, score in [0,1].
Scores describe the declared scorer's output. Include failed and rejected units as the source
contract specifies, not just successes. Exactly one of `lte` and `gte` is required; bounds
are nonnegative and mean-score bounds at most 1. Score sums may exceed 1; equality meets.

An aggregate monitor is a customer-side runtime primary with required window and episode,
omitted sampling (census), and `decision: {method: exact_aggregate_v1}` only.
`backend_v1`, promotion (below 1.8; see [TVL 1.8](#tvl-18-requirements-and-realizations)), burn factors, statistical decision fields, `min_samples`,
`max_unresolved_fraction`, `single_producer` and `limits` are forbidden.
It emits existing episode events, no `unit_violation`, and supports no local guard.
Existing response restrictions apply; below 1.8 there is no aggregate promotion monitor to authorize
`deploy: if_promoted` for the same requirement. A 1.8 module may declare one (see [TVL 1.8](#tvl-18-requirements-and-realizations)), and it authorizes it.

Use existing attribution and start-time placement. Identical unit replays count once;
compare values after exact decimal parsing, so `"1"` and `"1.0"` are equal replays.
Membership must be exactly boolean `true`, boolean `false` or the string `"unknown"`;
any other value, including numeric `1`, is an invalid record and makes the census incomplete.
Conflicting duplicates, unresolved membership/placement, incomplete terminal histories or
producer sequences, drops, and missing/invalid values prevent a complete census.
Source attestations and watermarks through end plus grace are required; conservation alone
cannot prove completeness. Missing or null coverage yields UNKNOWN(incomplete). Units arriving
after due make the census incomplete unless coverage attests otherwise; they must not be silently
discarded to produce MET. Before due return UNKNOWN(aggregate_pending); at due finalize.
Incomplete evidence is UNKNOWN(incomplete), even if a partial sum exceeds the bound;
a complete empty population is UNKNOWN(insufficient). Later arrivals and audit corrections
cannot rewrite the verdict, withdraw delivery or create another look.

For nonempty complete evidence let C be member count and S the exact sum. Compare S to the
bound for sum, or to C times the bound for mean. Never round a quotient or fill missing values
with zero. Invalid values make evidence incomplete. Check numeric encoding and precision/resource
limits before conversion to exact rationals; limits preventing exact arithmetic, including overlong
otherwise valid numeric strings, produce UNKNOWN(aggregate_precision_limit) rather than a conversion
error. These are deterministic observed-value checks, not tests of future quality or independently
verified source honesty.

### Composition and exchange

Aggregate identity includes kind, unit, canonical membership, operator, metric, source digest
and comparator direction, excluding bound. Tightening decreases `lte` or increases `gte`;
meet takes minimum or maximum respectively. Other identity changes are incompatible replacements.
Source differences cannot share a monitor floor (the minimum monitoring a pack imposes on modules, see [Module and pack placement](#module-and-pack-placement)); schedule compatibility still applies.
Persistence presence and both coordinates are immutable under overlay/meet. Packs rewrite
`trigger.monitor` canonically; persistence creates no new monitor or episode lifecycle.

New constructs select contract/local format `/3` at version "1.5". A version alone
keeps prior construct-based format selection; `/3` without a new construct is refused.
Count reports stay `/1`; aggregate reports use `tvl-runtime-report/2` with the exact
closed fields, disjoint count identities and customer-held-secret HMAC commitment in RFC 0005 §2.5.
For complete nonempty evidence, `sum` is required unless its omission carries
`unknown_reason: "aggregate_precision_limit"`, yielding UNKNOWN(aggregate_precision_limit);
otherwise its omission is `runtime_report_numeric`. The optional `unknown_reason` is a closed enum
containing only `aggregate_precision_limit`. For zero members, `sum` must be absent or `"0"`;
a nonzero sum is `runtime_report_numeric`. The entire sum string must match the minimal decimal
encoding; trailing characters, including a newline after `12.5`, are `runtime_report_numeric`.
Mean is reconstructed from exact sum/count. Sort deduplicated commitment units in ascending order by
the UTF-8 bytes of the canonical JSON of each unit key object `{agent, environment, unit_id, unit_kind}`,
with canonical object key order. Old schemas are frozen and unknown tags refused.
Only allowlisted numeric summaries, enums, times, commitments and opaque references project.
Authored persistence integers project; its evaluation results and histories do not.
Individual values, identifiers, scorer code and customer content remain local. Summaries may
be sensitive; no anonymization or observability privacy guarantee is made.
Existing 1.4 meanings, diagnostics and fixed-toolchain artifact bytes are preserved when neither
addition is used. These compatibility statements were accepted with RFC 0005 on 2026-10-23.

## TVL 1.8: Requirements and Realizations

[RFC 0013](../../formalization/rfc-0013-requirements-and-realizations.md) was accepted on 2026-12-07 as TVL 1.8.0.
Everything here requires `tvl_version: "1.8"` or `"1.9"`. A module that declares an older version keeps its meaning, its diagnostics
and its gate decisions; declaring 1.8 is the opt-in to the realized rule below. The formal definitions are in
[formal semantics §12.7](../../formalization/tvl-formal-semantics.md) (Definition "Realized" and the minimum-k lemma).

### Requirement, Realization and the three parts

A **Requirement** is a limit on an Evaluator check or on a Metric: an entry of `requirements`. A **Realization** is its own
entry in the new root section `realizations`. It says what makes one Requirement hold and be tested. It has three parts:

| Part | What it is |
|---|---|
| implementation component | what in the agent is meant to make the limit hold: one or more Variables (a `tvars` or `cvars` name) or code identifiers |
| testing component | how many examples of the Evaluation set test it, counted per partition: **tuning** and **Holdout** (the gate set) |
| checker | the Evaluator check that decides each example; for a Requirement on a Metric, the metered Metric |

Which parts apply depends on the limit form, so that no part is silently absent:

| Requirement | Implementation | Testing component | Checker |
|---|---|---|---|
| checker-based `rate_bound` or `zero_tolerance` | required | required | the checker of the `violation` predicate |
| `zero_tolerance` with an exact pattern; `rate_bound` with a `metric` predicate | required | required | not applicable: the predicate decides each example (the report prints `predicate`) |
| `aggregate_bound` | required | none: every unit of the gate set is metered | the Metric `aggregate.metric` of the requirement (the report prints the metric name) |
| no promotion-phase monitor (`recovery_time`, `evidence_liveness`, runtime-only monitors) | no Realization required | none | none |

There is exactly one Realization per Requirement that needs one.

### The three requirement extensions

**A checker for `zero_tolerance`.** `violation` may be a checker predicate when every monitor of the requirement has
`evidence.source` `evaluation_set` or `customer_side`. This states "no example may fail checker C". The gate rows are the
existing ones (see the release gate under [Verdicts, states and reasons](#verdicts-states-and-reasons)): unresolved or
unplaceable units are `UNKNOWN(engine_required)`; then incomplete evidence is `UNKNOWN(incomplete)`; one violation is
`BREACHED`; fewer than `min_samples` units is `UNKNOWN(insufficient)`; otherwise `MET`. Below 1.8 a checker under
`zero_tolerance` stays `runtime_zero_tolerance_inexact`; another evidence source is `runtime_zero_tolerance_checker_source`.

```yaml
requirements:
  - name: no_unsafe_answer
    kind: zero_tolerance
    unit: invocation
    violation: { checker: "customer:M4", label_in: [failed] }
```

**`aggregate_bound` at promotion.** An `aggregate_bound` requirement may have a monitor with `phase: promotion`,
`evidence: {source: evaluation_set}` and `decision: {method: exact_aggregate_v1}`. It judges the gate set (the Holdout when
one is declared). The Metric registry gains `latency_ms` beside `cost_usd` and `score`. The candidate bundle carries the
outcome as `monitor_outcomes.<monitor>: {n, sum, complete}`, where `sum` is an exact decimal string. `complete` not true is
`UNKNOWN(incomplete)`; a complete outcome with `n` = 0 is `UNKNOWN(insufficient)`. Otherwise `op: sum` compares `sum` with
the bound and `op: mean` compares `sum` with the bound times `n`, in exact rational arithmetic with no division. A `sum` whose
encoding is malformed or longer than the numeric limit is `UNKNOWN(aggregate_precision_limit)`, not a conversion error.
A meeting aggregate is `MET`, otherwise `BREACHED`. Below 1.8 there is no promotion aggregate monitor.

```yaml
requirements:
  - name: mean_cost
    kind: aggregate_bound
    unit: invocation
    aggregate: { op: mean, metric: cost_usd, source_digest: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }
    bound: { lte: 0.05 }
monitors:
  - name: mean_cost_gate
    requirement: mean_cost
    phase: promotion
    evidence: { source: evaluation_set }
    decision: { method: exact_aggregate_v1 }
```

**`blocks_promotion`.** An optional boolean on every requirement, default `true`. When `false`, the promotion monitors of the
requirement are evaluated and reported, and are left out of the promotion join: a `BREACHED` non-blocking
monitor does not turn `Promote` into `Reject`. `tvl-ci-gate` still shows its verdict, marks it `blocks_promotion: false` in the
evidence; the requirement table and the monitor's `requirement_verdict` carry the result (there is no separate list of non-blocking monitors, RFC 0014). Runtime monitors are unaffected.
Composition may only tighten it: an overlay may not set `false` on a requirement its base blocks on (`runtime_overlay_weakens`),
and a module may not set `false` on a requirement a pack floor blocks on (`requirement_weaker_than_floor`).

```yaml
requirements:
  - name: tone_check
    kind: rate_bound
    unit: invocation
    violation: { checker: "customer:M7", label_in: [failed] }
    max_rate: 0.20
    blocks_promotion: false
```

The kind of a Requirement in the concept is not a new field; the limit form decides:

| Concept | Limit form |
|---|---|
| accuracy "at least x" | `rate_bound`, checker `violation`, `max_rate = 1 - x` |
| safety "no failed check" | `zero_tolerance`, checker `violation` |
| safety "at most x % fail" | `rate_bound` |
| cost or latency "at most x" | `aggregate_bound` with `bound.lte` |

"Exactly x" for x below 1, and "at most x" on an accuracy check, have no one-sided gate row and are not statable.

### Evaluation set keys

| Key | Type | Meaning |
|---|---|---|
| `dataset` | identifier or URI | the tuning set; in a 1.8 module it must match `^[A-Za-z0-9._:/@+-]{1,256}$` (`evaluation_set_dataset_not_identifier`) |
| `version` | integer >= 0 | the Evaluation set version at which the counts were taken |
| `examples` | integer >= 0 | number of tuning examples |
| `holdout.dataset` | identifier or URI | the gate set, same pattern |
| `holdout.seed`, `holdout.digest` | integer; `sha256:<64 hex>` | optional reproducibility fields |
| `holdout.examples` | integer >= 0 | number of Holdout examples |
| `holdout.sealed` | boolean, default `false` | the Holdout was fixed before any search and no search observation came from it; a promotion monitor with `sealed` not `true` is the warning `holdout_not_sealed` |

Example identifiers never appear in a module: only counts, so customer-chosen names stay out. An example may be tagged for more
than one requirement, so per-requirement counts can add up to more than the partition total. See also
[Evaluation Set](#evaluation-set).

### The `realizations` section

```yaml
realizations:
  - name: R4_realization          # runtime identifier; its own namespace
    requirement: R4               # a requirements entry; at most one Realization per requirement
    status: confirmed             # confirmed | stale
    implementation:
      - variable: prompt_variant  # must name a tvars or cvars entry
      - code: agent.redact_secrets  # dotted identifier, at most 128 characters, opaque to TVL
    checker: "customer:M4"        # must equal the checker of the requirement's violation predicate
    examples: { tuning: 22, holdout: 12 }
```

| Field | Type | Rules |
|---|---|---|
| `name` | `ident` | required; a duplicate is `realization_duplicate_name`; equal to a tvar, cvar, policy or composite name is `runtime_name_collision` |
| `requirement` | `ident` | required; must name a requirement (`realization_unknown_requirement`); a second Realization for it is `realization_duplicate` |
| `status` | `confirmed` or `stale` | absent is read as `stale`; a stale Realization does not count; the authoring tool sets it, TVL does not detect staleness |
| `implementation` | list | each entry has exactly one of `variable` (must resolve: `realization_unknown_variable`) or `code` (`realization_invalid_code_ident`) |
| `checker` | catalogue id or `customer:<ident>` | `realization_invalid_checker` otherwise; absent on a checker-based requirement is `realization_missing_checker`; unequal is `realization_checker_mismatch`; for an `aggregate_bound` requirement it must be absent |
| `examples` | `{tuning, holdout}` | non-negative integers; absent is read as 0; above the partition total is `realization_examples_exceed_partition`; absent on an `aggregate_bound` requirement |

A TVL file carries identifiers, counts and enums only, never prompt text, example text or free-text names.

### When a Requirement is realized

A Requirement with at least one promotion-phase monitor, in a 1.8 module, is **realized** when all of these hold:

*   exactly one Realization names it and its `status` is `confirmed`;
*   `evaluation_set.holdout` is declared (`realization_holdout_not_declared`);
*   it has at least one valid implementation reference (`realization_missing_implementation`);
*   its checker is present and equal to the checker of the `violation` predicate, where a checker applies;
*   unless it is an `aggregate_bound` requirement: at least one tuning example (`realization_no_tuning_examples`) and a Holdout
    count of at least the minimum of the evidence rule below (`realization_too_few_examples`);
*   a `zero_tolerance` promotion monitor declares `decision.min_samples` (`realization_min_samples_required`).

Otherwise the requirement is `requirement_not_realized`, naming the missing parts from the closed set `implementation`,
`checker`, `examples`. These are errors when the requirement blocks promotion and `info` findings (reported, not refused) when `blocks_promotion` is `false`,
except the three checker findings (`realization_missing_checker`, `realization_checker_mismatch`, `checker_not_realized`),
which are always errors because the limit would be judged on the wrong check. Every checker of a `violation` predicate of a
requirement with a promotion monitor must be named by some confirmed Realization (`checker_not_realized`); a checker used only
in `among` selects the population and is not counted. A module in which a blocking requirement is not realized does not
validate, and `tvl-ci-gate` refuses it with the lint's code before it evaluates anything. A Realization for a requirement
without a promotion monitor gets the reference checks only. The full list is in the
[error code catalog](https://github.com/Traigent/tvl/blob/main/docs/reference/error-codes.md#tvl-18-diagnostics-rfc-0013).

### The evidence rule, in plain language

How many examples do you need before the check can say "the limit holds"? If a limit says "at most 10 % of answers may fail"
and you tested 5 answers and none failed, that is encouraging but it proves little: five good answers in a row still happen about one time
in six when the true failure rate is 30 %. The gate asks for a stated confidence, say 95 %, and a limit holds at that confidence only when the
observed failures would be unlikely if the true rate were at the limit. With too few examples this is impossible even when
every example passes. So TVL computes the smallest number of Holdout examples that can still reach MET with zero failures, and
refuses a module whose Holdout count is below it. To need fewer examples, declare a lower `confidence`, in the open.

For a `rate_bound` promotion monitor under `clopper_pearson_rational_v2`, with limit `max_rate` and confidence c, MET needs no
more failures than the exact binomial test allows. The best case is no failure, which is reachable exactly when
n >= max(n\*, `min_samples`), where n\* is the smallest n with (1 - `max_rate`)^n <= 1 - c, computed in exact rational
arithmetic. The comparison is not strict, as in the gate. The minimum is:

| Required pass rate (`max_rate`) | c = 0.95 | c = 0.90 | c = 0.80 |
|---|---|---|---|
| 0.80 (`max_rate` 0.20) | 14 | 11 | 8 |
| 0.90 (`max_rate` 0.10) | 29 | 22 | 16 |
| 0.95 (`max_rate` 0.05) | 59 | 45 | 32 |

A requirement with several promotion monitors needs the maximum of their minimums, and the diagnostic names the monitor that
sets it.

**Zero tolerance.** There is no statistical minimum: the gate counts exactly (rows 1 to 5). The monitor must declare
`decision.min_samples`, and that value is the minimum. The report's `best_bound` column shows what that many clean examples
support, as a reporting convention at confidence 0.95: a failure rate of at most 1 - 0.05^(1/k). With k = 8 clean examples
that is 31.3 %, with k = 12 it is 22.1 %, with k = 22 it is 12.8 % (rounded up to 0.1 percentage point; the exact value is about 12.73 %). A small `min_samples` is allowed; the report shows what it buys.

**Aggregate bound.** No example minimum: every unit is metered, and only completeness matters.

**Tuning.** Only "at least one tagged example".

### Results at promotion

The static state of a requirement (`realized`, `not_realized`, `too_few_examples`) is separate from its result at promotion,
which comes from the gate. Each promotion monitor has exactly one result, a function of the monitor's own answer:

| Result at promotion | When | Gate verdict |
|---|---|---|
| `met` | the promotion monitor answers `MET` | `MET` |
| `not met` | the promotion monitor answers `BREACHED` | `BREACHED` |
| `design too small` | the monitor answers `UNKNOWN(insufficient)`, or `UNKNOWN(inconclusive)` with fewer examples than the minimum: even a perfect score leaves the bound above the limit | `UNKNOWN(insufficient)` or `UNKNOWN(inconclusive)` |
| `not shown` | the monitor answers `UNKNOWN(inconclusive)` and the count reaches the minimum: the design is large enough, but this outcome does not show the limit holds | `UNKNOWN(inconclusive)` |
| `NoDecision` with its reason | any other `UNKNOWN`: `incomplete`, `engine_required`, `aggregate_precision_limit` | `UNKNOWN(reason)`; the reason is not renamed |

The result is never derived from a printed bound: bounds are rounded outward to 0.1 percentage point, so a line may print a
bound equal to the limit and still be `met`. A requirement in state `too_few_examples` can never be `met`: its result is
`design too small`, or `not met` if the monitor breaches. "Design too small" is not "not met": it is the static twin of the
gate's `UNKNOWN(insufficient)`. A requirement with several promotion monitors gets one row per monitor and a `*` row: any
`not met` gives `not met`; all `met` gives `met`; otherwise the first of `NoDecision`, `design too small`, `not shown`. The gate's join is
unchanged: `Reject` before `NoDecision` before `Promote`, except that monitors of a requirement with `blocks_promotion: false`
are reported and left out.

**Bundle binding.** For a realized requirement the gate also checks the `n` that a promotion monitor reports against the
Holdout count of its Realization. Without `among`, `n` must equal the count; with `among`, the filter can only remove
examples, so `n` must be at most the count. Otherwise the candidate bundle is not promotion-ready with the readiness issue
`realization_count_mismatch` (same exit behaviour as `missing_monitor_counts`), so a stale count cannot pass. A metered
`aggregate_bound` requirement has no count and no binding. With `among`, `n` may fall below the minimum while the count does
not: `n` below `min_samples` is `UNKNOWN(insufficient)`; between `min_samples` and n\* with no failure it is
`UNKNOWN(inconclusive)`. Neither can promote.

### The report command

`tvl-lint --realizations <module>` prints one row per requirement and promotion monitor (and a `*` row when a requirement has
several), then the diagnostics and notes, and exits non-zero when a blocking requirement is not `realized`. It reads the module
file alone, so it has no observations: the `verdict` column is only `design_too_small`, `not_shown` or `-`. A requirement without a
promotion-phase monitor is listed with state `-`.

```text
requirement  monitor  limit_form       blocks  realization     impl  checker      tuning  holdout  minimum  limit  best_bound  pass_good  pass_limit  state             verdict           missing_part
R1           R1_gate  rate_bound       true    R1_realization  2     customer:M1  40      14       29       10.0%  19.3%       0.0%@5%    0.0%@10%    too_few_examples  design_too_small  examples
R4           R4_gate  zero_tolerance   true    R4_realization  2     customer:M4  22      12       12       0      22.1%       88.6%@1%   54.0%@5%    realized          not_shown         -
R6           R6_gate  aggregate_bound  true    R6_realization  1     cost_usd     -       -        -        -      -           -          -           realized          -                 -

error  realization_too_few_examples  requirement=R1 partition=holdout have=14 minimum=29 missing_part=examples
note   R1: design too small to pass: 14 Holdout examples, best-case upper bound 19.3 % against limit 10 %; 29 is the least that can be met, and a true 5 % failure rate passes 22.6 % of the time at 29 and 81.3 % at 179
exit status: 1
```

The `checker` column holds the checker id, `predicate` when the predicate itself decides each example, or the Metric name for
an `aggregate_bound` requirement. New columns: `limit` is the exact declared limit rate as a percentage, never rounded (`0` for `zero_tolerance`); `best_bound` is the exact
one-sided upper bound on the failure rate if every Holdout example passes, rounded up to 0.1 percentage point, at the monitor's
confidence (0.95 for `zero_tolerance`); `pass_good` and `pass_limit` are the chance that the monitor answers `MET` when the true
failure rate is the value after `@`: half the limit and the limit for a `rate_bound`, 1 % and 5 % for `zero_tolerance`. The chance
is computed exactly over the failure counts for which the monitor answers `MET`. For a `rate_bound`, `pass_limit` never exceeds 1 - confidence. For `zero_tolerance` it has no such bound: the 5 % is only a reference value, and with a small `min_samples` the chance of `MET` at that rate can be large.
A requirement whose `pass_good` is below 80 % gets one note line. `tvl-ci-gate` prints a table with the same columns for the counts
it was given (`n`, `k`, `upper_bound`, `lower_bound`, `minimum`, `pass_good`, `pass_limit`, `verdict`) after `Reason:`, and the JSON
evidence of each promotion monitor carries them as `requirement`, `limit`, `upper_bound`, `lower_bound`, `minimum`, `pass_good`,
`pass_limit` and `requirement_verdict`.

### A fuller verdict: the worked example in plain language

R1: at most 10 % of answers may fail checker M1. The Holdout has 14 examples. Even if all 14 pass, the most we can say at 95 %
confidence is that the failure rate is at most 19.3 %, above 10 %: the design is too small to pass (verdict `design_too_small`).
It needs 29; with 29, an agent whose true failure rate is 5 % passes 22.6 % of the time, with 179 examples, 81.3 %. With 29
examples and 1 failure the bound is 15.4 %: `not_shown`. With 0 failures it is 9.9 %: `met`.

### Worked example

Three requirements and three Realizations (file `spec/examples/realizations-1.8/01-release-requirements.tvl.yml`). Ids are
neutral. R1 is an accuracy limit: at most 10 % of examples may fail checker M1, at confidence 0.95. R4 is a safety limit: no
example may fail checker M4, and its monitor declares `min_samples: 12`. R6 is a cost limit judged at promotion on the Holdout.

`tvl-validate` reports this file with `realization_too_few_examples` for R1 (a Holdout of 14, minimum 29): the file is deliberately too small to pass, so that the verdict `design_too_small` can be shown. `02-release-requirements-realized.tvl.yml` is the same module with a Holdout of 40 examples and 29 tagged for R1.

```yaml
tvl:
  module: examples.realizations.release_requirements
tvl_version: "1.8"
environment:
  snapshot_id: "2026-12-01T00:00:00Z"
evaluation_set:
  dataset: release_requirements_tuning
  version: 3
  examples: 50
  holdout:
    dataset: release_requirements_holdout
    digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    examples: 26
    sealed: true
tvars:
  - name: prompt_variant
    type: enum[str]
    domain: [v1, v2, v3]
  - name: temperature
    type: enum[float]
    domain: [0.0, 0.3, 0.7]
  - name: max_output_tokens
    type: enum[int]
    domain: [256, 512, 1024]
objectives:
  - name: quality
    direction: maximize
promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  min_effect:
    quality: 0.02

requirements:
  - name: R1                       # accuracy: at most 10 % of examples fail checker M1
    kind: rate_bound
    unit: invocation
    violation: { checker: "customer:M1", label_in: [failed] }
    max_rate: 0.10
  - name: R4                       # safety: no example fails checker M4
    kind: zero_tolerance
    unit: invocation
    violation: { checker: "customer:M4", label_in: [failed] }
  - name: R6                       # cost: mean cost per invocation at most 0.05
    kind: aggregate_bound
    unit: invocation
    aggregate:
      op: mean
      metric: cost_usd
      source_digest: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    bound: { lte: 0.05 }

monitors:
  - name: R1_gate
    requirement: R1
    phase: promotion
    evidence: { source: evaluation_set }
    decision:
      method: clopper_pearson_rational_v2
      confidence: 0.95
      false_alarm_budget: 0.05
  - name: R4_gate
    requirement: R4
    phase: promotion
    evidence: { source: evaluation_set }
    decision: { method: exact_count_v1, min_samples: 12 }
  - name: R6_gate
    requirement: R6
    phase: promotion
    evidence: { source: evaluation_set }
    decision: { method: exact_aggregate_v1 }

realizations:
  - name: R1_realization
    requirement: R1
    status: confirmed
    implementation:
      - variable: prompt_variant
      - variable: temperature
    checker: "customer:M1"
    examples: { tuning: 40, holdout: 14 }
  - name: R4_realization
    requirement: R4
    status: confirmed
    implementation:
      - variable: prompt_variant
      - code: agent.redact_secrets
    checker: "customer:M4"
    examples: { tuning: 22, holdout: 12 }
  - name: R6_realization
    requirement: R6
    status: confirmed
    implementation:
      - variable: max_output_tokens
```

R1 needs 29 Holdout examples (table above) and has 14, so it is `too_few_examples`, and the module does not validate. Its
monitor could never answer MET, even with no failures. R4 meets its declared `min_samples`. R6 needs only its implementation
component. The exit status is 1 because R1 blocks promotion and is not `realized`. Setting `blocks_promotion: false` on R1
turns the error into an `info` finding and leaves R1 out of the join. The file `02-release-requirements-realized.tvl.yml` is the same
module with 29 Holdout examples for R1 (all requirements realized), and `03-release-gate-on-eval-set.tvl.yml` is the 1.8 twin
of the 1.3 release-gate example.

### What TVL does not check

That the named code identifier exists or does what is claimed; that the checker is accurate; that tagged examples really
exercise the requirement; that the Holdout was never seen. These are claims of whoever confirms the Realization. TVL also cannot
tell an opaque identifier from a descriptive one: the patterns bound the shape of every new string (no whitespace, no free text),
not its meaning, so keeping dataset URIs, checker ids and code identifiers opaque is an obligation of the author and of the
authoring tool. The realized rules are static facts about the module, not a theorem about the agent. The Lean proof of the
minimum-k lemma is not yet formalized.
