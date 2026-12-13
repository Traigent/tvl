/-
  TVL - Tuned Variables Language
  Non-vacuity examples for the theorems that take hypotheses

  Each `example` below applies a theorem to concrete arguments that satisfy its
  hypotheses, so the hypotheses are shown to be satisfiable (an unsatisfiable
  hypothesis bundle would make the theorem vacuous; see finding F-001, whose repaired
  instance is in `TVL.SMTWitness`). Theorems with no hypothesis beyond universally
  quantified data (`conservative_extension`, `structural_projection`,
  `promotion_refinement`, `join_empty`, `join_promote_iff`, `severity_meet_glb`) have
  no bundle to witness and are not repeated here. `compose_partial_statement` and
  `compiled_contract_correct_statement` are `def : Prop` targets that nothing proves,
  so there is nothing to apply.
-/

import TVL.Dominance
import TVL.TypeSoundness
import TVL.Runtime.Backend
import TVL.Runtime.BinomialLaw

namespace TVL.Examples

open TVL.Runtime

/-- Theorem 4.1 (`type_soundness`): a well-typed formula under a respecting configuration. -/
example :
    ∃ b : Bool, evalFormula (Formula.atom (Atom.eq "x" (Val.vbool true)))
      (fun _ => some (Val.vbool true)) = some b := by
  refine type_soundness (Context.empty.extend "x" (Ty.base BaseType.bool)) _ _ ?_ ?_
  · refine FormulaWellTyped.tAtom _ _ ?_
    exact AtomWellTyped.tEq _ _ _ (Ty.base BaseType.bool) (by simp [Context.extend]) rfl
      (HasValType.vbool _)
  · intro x τ hx
    simp only [Context.extend] at hx
    split at hx
    · simp at hx; subst hx; exact ⟨Val.vbool true, rfl, HasValType.vbool _⟩
    · simp [Context.empty] at hx

/-- Lemma 9.2 (`normalized_diff_composition`): applied to values meeting both premises. -/
example : normalizedDiff Direction.maximize 0 0 ≥ -(2 * (0 : Int)) :=
  normalized_diff_composition Direction.maximize 0 0 0 0
    (by simp [normalizedDiff, Direction.sign]) (by simp [normalizedDiff, Direction.sign])

/-- Theorem 12.4 (`tail_mono_p`): `0 ≤ p ≤ q ≤ 1`, `j ≤ j' ≤ N` has solutions. -/
example : realUpper 1 0 0 ≤ realUpper 1 1 0 ∧ realLower 1 1 0 ≤ realLower 1 0 0 ∧
    realUpper 1 0 1 ≤ realUpper 1 0 0 ∧ realLower 1 0 0 ≤ realLower 1 0 1 :=
  tail_mono_p 1 0 1 0 1 (le_refl _) (by norm_num) (le_refl _) (by norm_num) (le_refl _)

/-- Rational count monotonicity (ingredient of Theorems 12.5 and 12.6). -/
example : upperTail 1 0 1 ≤ upperTail 1 0 0 :=
  upper_mono_count 1 0 1 0 (le_refl _) (by norm_num) (by norm_num)

example : lowerTail 1 0 0 ≤ lowerTail 1 0 1 :=
  lower_mono_count 1 0 1 0 (le_refl _) (by norm_num) (by norm_num)

/-- `binomial_good_window` (ingredient of Theorem 12.5): `p ≤ θ` has solutions. -/
example : GoodWindow (PMF.binomial (0 : NNReal) (by norm_num) 1).toMeasure
    (fun i => (i : ℕ)) 1 (0 : ℚ) :=
  binomial_good_window 1 0 (by norm_num) 0 (le_refl _) (by norm_num) (by norm_num)

/-- `binomial_bad_window` (ingredient of Theorem 12.6): `θ ≤ p` has solutions. -/
example : BadWindow (PMF.binomial (1 : NNReal) (le_refl _) 1).toMeasure
    (fun i => (i : ℕ)) 1 (1 : ℚ) :=
  binomial_bad_window 1 1 (le_refl _) 1 (by norm_num) (le_refl _) (by norm_num)

/-- `bad_lower_bound` (ingredient of Theorem 12.6): a probability measure, a measurable
    count and a bad window exist together. -/
example : (PMF.binomial (1 : NNReal) (le_refl _) 1).toMeasure
      {ω | (ω : ℕ) ≤ 0} ≤ ENNReal.ofReal (realLower 1 ((1 : ℚ) : ℝ) 0) :=
  bad_lower_bound (PMF.binomial (1 : NNReal) (le_refl _) 1).toMeasure
    (fun i : Fin (1 + 1) => (i : ℕ)) (measurable_of_countable _) 1 0 1 (by norm_num)
    (le_refl _) (binomial_bad_window 1 1 (le_refl _) 1 (by norm_num) (le_refl _) (by norm_num))

/-- Theorem 12.7 (`horizon_false_alarm`): a family, allocations and a budget exist. -/
example : MeasureTheory.Measure.dirac () (⋃ i : Fin 1, (∅ : Set Unit)) ≤ 0 :=
  horizon_false_alarm (MeasureTheory.Measure.dirac ()) (fun _ => ∅) (fun _ => 0) 0
    (fun _ => by simp) (by simp)

/-- Theorem 12.10 (`backend_profile_roundtrip`): the supplied equivalences exist. -/
example (p : Backend.LocalProfile ℕ ℕ) (b : Backend.Profile ℕ ℕ) :
    Backend.lift (Equiv.refl ℕ) (Equiv.refl ℕ) (Backend.lower (Equiv.refl ℕ) (Equiv.refl ℕ) p) = p ∧
    Backend.lower (Equiv.refl ℕ) (Equiv.refl ℕ) (Backend.lift (Equiv.refl ℕ) (Equiv.refl ℕ) b) = b :=
  Backend.backend_profile_roundtrip _ _ p b

end TVL.Examples
