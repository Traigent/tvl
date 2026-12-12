# OPALCore Lean Mechanization

This document is the authoritative entry point for the OPAL declarative-core mechanization in Lean.

OPAL is the language described in the OPAL appendix of the TVL paper manuscript (see the
header of `OPALCore.lean`). This repository has no separate OPAL language reference; the constructs modelled here
are exactly those listed below and defined in the Lean file: assignment (`x = v`), domain
binding (`x in D`, resolved from an optimizer snapshot), guarded constraints
(`when x is v: φ`), `given` policies and callable templates.

- Source file: `proofs/TVL/OPALCore.lean`
- Namespace: `TVL.OPALCore`
- Scope: declarative OPAL core (assign/in/when/given/callable templates), not host-language `def` body interpretation

## Scope Boundaries

- Mechanized:
  - snapshot/store state model
  - assignment vs. domain binding semantics
  - `when` lowering equivalence
  - typed callable-domain interface checks
  - `given`-policy snapshot-preservation envelope
  - template argument typing (including nested/compositional templates)
  - argument completeness checks against required parameters
  - every evaluation gives `ok` or `error` (`core_progress_except`: a statement about the `Except EvalError` result type, not a deadlock-freedom or termination result)
- Intentionally abstracted:
  - optimizer learning internals
  - host runtime effects inside opaque function bodies
  - full TVL promotion statistics in Lean

## Theorem Index (OPALCore)

### Declarative Core
- `evalDecl_deterministic`
- `evalDecl_preserves_snapshot`
- `evalDecls_preserves_snapshot`
- `when_lowering_faithful`

### Typed Callable Domains + `given`
- `resolve_callable_interface_sound`
- `evalDecl_preservation_except`
- `evalDecl_given_preserves_snapshot`
- `evalDeclsE_preserves_snapshot`
- `core_progress_except`

### Template-Aware Callable Resolution
- `resolve_template_interface_sound`
- `resolve_template_arguments_sound`
- `core_progress_except_template`

### Nested/Compositional Templates + Completeness
- `resolve_template_choice_sound_nested`
- `resolve_template_interface_sound_nested`
- `resolve_template_arguments_sound_nested`
- `resolve_template_arguments_complete`
- `evalDeclE_template_preservation_except_nested`
- `core_progress_except_template_nested`

## Trusted Assumptions and Design Choices

- Host execution is outside the mechanized core. The OPAL/host boundary assumptions are stated in Appendix A of the TVL paper manuscript, which is not published in this repository; within this repository, the boundary is the scope list above.
- Nested template typing uses finite fuel (`templateFuelN`, `templateArgFuelN`) to model finite source trees while keeping proofs tractable.
- Registry well-formedness is captured by `wellFormedRegistryN` and used in completeness lemmas.

## Build and Check

```bash
cd proofs
lake build
```

For focused iteration:

```bash
cd proofs
lake build TVL.OPALCore
```

