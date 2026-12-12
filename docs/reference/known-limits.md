# Known Limits

These are inputs on which the tools of this repository behave in a way you should know about. Each entry gives an example input, what happens, and what to do instead. They are not fixed; they are stated here so that nobody finds them by surprise.

Two entries can make the promotion gate promote a candidate that it should not. They come first, and their first sentence says so.

## The gate can promote wrongly

### A chance constraint or a band written with more than 17 significant digits

This can make the gate promote a candidate that fails the exact check. The gate reads a number from a YAML file as the shortest decimal that names the same binary64 value, so digits beyond the 17th are lost.

Example: a chance constraint with `threshold: 0.5` and `confidence: 0.500000000000000001`, and a candidate with `violations: 0, trials: 1`. The exact upper bound is `0.500000000000000001`, which is above the threshold. The gate reads the confidence as `0.5`, finds the bound equal to the threshold, and promotes. A band `target: [0, 1]` with a candidate `mean: 1.000000000000000001` is read as `mean: 1.0`, a point on the edge, and gives `NoDecision` where the exact value would be `Reject`.

What to do instead: write threshold, confidence, band edges and means with at most 15 significant digits. A rule that needs more digits than that is not one the gate can enforce.

### A derived constraint against a context value written with more than 17 significant digits

This can make the gate promote a candidate whose pinned environment breaks a derived precondition. The checker reads a context value from the shortest decimal of its binary64 value.

Example: `environment.context.x: 0.30000000000000000001` and the constraint `require: "env.context.x <= 0.3"`. The exact value is above `0.3`. `tvl-check-operational` and the gate read `x` as `0.3` and accept it.

What to do instead: write context values with at most 15 significant digits, or as integers. Write the limit in the constraint with the same number of digits.

## The gate refuses or misreports

### Very large means with a very small standard deviation

Example: `accuracy` summaries with `mean: 100000000000000` and `mean: 100000000000001`, both with `std: 0.1` and `n: 50`. The difference is large in units of the standard error, but the gate gives `NoDecision`: a standard deviation smaller than about 32 times the binary64 spacing at the size of the means is treated as zero, so that rounding noise is never taken for real spread.

What to do instead: report the evidence as a difference from a common baseline, so that the values are small, or give the samples.

### Two schema errors in one module report one error without paths

Example: a module with an unknown key `environment.extra` and `promotion_policy.adjust: bogus`. `tvl-ci-gate` stops at the first schema error and prints one message without the `issues` list.

What to do instead: run `tvl-validate` or `tvl-lint` on the module first. They list every issue with its path.

### A trial count of 2^64 or more

Example: `chance_outcomes.harm: {violations: 0, trials: 100000000000000000000}`. The gate exits with code 2 and a message from the numeric library, not with a decision.

What to do instead: use a trial count below 18446744073709551616 (2^64). A count that large is not a measurement a run can make.

### An alpha below 1e-300

Example: `promotion_policy.alpha: 1.0e-301` with two arms that differ by a very wide margin. The gate floors every p-value at `1e-300` before it compares it with alpha, so no test can pass, and the decision is `NoDecision`.

What to do instead: use an alpha of at least `1e-300`.

### A band edge beyond half the largest float

Example: a band `target: {center: 1.2e308, tol: 1.2e308}` with both arms at `mean: 1.2e308`. The upper edge, `2.4e308`, is outside the float range. The gate promotes, correctly, but `--json` prints `"band_upper": Infinity`, which is not valid JSON, and a strict JSON reader refuses the output.

What to do instead: keep band edges, means and tolerances below `8e307` in absolute value.

## Composition and domains

### Meet of two modules whose numbers differ beyond the 17th digit

Example: two modules with `environment.context.x: 0.1` and `environment.context.x: 0.100000000000000001`. `tvl-compose A --meet B` treats the two values as different and keeps the value of the first operand, so the result depends on the order of the operands, and nothing says which was chosen.

What to do instead: write the same value in both modules, with at most 15 significant digits.

### Two domain values that read as one float

Example: an `enum[float]` domain `[0.1, 0.100000000000000001]`. Both values are read as `0.1`, so `tvl-lint` reports `duplicate_domain_value`, although the two numbers are different.

What to do instead: list each float once, with at most 15 significant digits.

## Generated contract files

### A trailing newline in a value

Example: a runtime contract or local file in which a value that should match a pattern, such as an identifier, ends with a newline: `name: "latency\n"`. The earlier runtime schemas (`tvl-runtime-contract`, `tvl-runtime-local`, their version 2 forms and `tvl-runtime-report`) use patterns ending in `$`, and in Python and some other regular-expression engines `$` also matches before a final newline. The schema accepts the value. Newer schemas use `(?!\n)$` and refuse it.

What to do instead: do not edit generated contract files by hand. The tools never write a newline inside a value. If you must validate a file from another source, validate it with the TVL command that reads it, not only with a JSON Schema validator.
