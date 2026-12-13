/-
  TVL - Tuned Variables Language
  Non-vacuity witness for `smt_encoding_soundness` and `satisfiability_preservation`

  A concrete module with a boolean variable, a one-value boolean variable, an integer,
  a float-grid variable and an enum variable; a concrete decoder, its encoder and its
  enum index; a proof that they satisfy `WellFormedDecode` and the domain roundtrip;
  and examples that apply both theorems. If the hypotheses of either theorem were
  unsatisfiable again (finding F-001 of the 2026-12 review), this file would not build.

  Scope: this witnesses that the hypotheses can be met by one decoder. It does not
  say anything about the production encoder (python/tvl), which is not modelled in Lean.
-/

import TVL.SMTEncoding

namespace TVL
namespace SMTWitness

/-- Precision factor of the float grid: `vfloat r` stores `r = value * 5`. -/
def P : PrecisionFactor := 5

/-- Typing context of the example module. -/
def Γ : Context
  | "b" => some (Ty.base BaseType.bool)      -- boolean, domain {true, false}
  | "b1" => some (Ty.base BaseType.bool)     -- boolean with the one-value domain {true}
  | "n" => some (Ty.base BaseType.int)       -- integer, domain {-1, 0, 1, 2}
  | "f" => some (Ty.base BaseType.float)     -- float grid, domain {0.0, 1.0, 2.0} at P = 5
  | "mode" => some (Ty.enum BaseType.str)    -- enum {"a", "b"}
  | _ => none

/-- Declared domains. -/
def dom : VarName -> List Val
  | "b" => [Val.vbool true, Val.vbool false]
  | "b1" => [Val.vbool true]
  | "n" => [Val.vint (-1), Val.vint 0, Val.vint 1, Val.vint 2]
  | "f" => [Val.vfloat 0, Val.vfloat 5, Val.vfloat 10]
  | "mode" => [Val.vstr "a", Val.vstr "b"]
  | _ => []

def inDom (x : VarName) (v : Val) : Prop := v ∈ dom x

/-- Enum index: "a" ↦ 0, "b" ↦ 1, undefined elsewhere. (The theorems need no injectivity
    hypothesis; injectivity on members is what makes a decoder exist.) -/
def idx : Val -> Option Nat
  | Val.vstr s => if s = "a" then some 0 else if s = "b" then some 1 else none
  | _ => none

/-- Decoders per type. Out-of-domain SMT integers decode to a junk integer value, which
    never equals a constant of the variable's type. -/
def decBool (n : SMTVal) : Val :=
  if n = 1 then Val.vbool true else if n = 0 then Val.vbool false else Val.vint n

def decEnum (n : SMTVal) : Val :=
  if n = 0 then Val.vstr "a" else if n = 1 then Val.vstr "b" else Val.vint n

/-- The concrete decoder. It is a total mathematical function: it returns a junk integer
    for invalid boolean or enum codes. It is evidence that the hypotheses can be met, not
    evidence about any decoder in the Python tooling. -/
def decode : SMTVar -> SMTVal -> Option Val := fun x n =>
  match Γ x with
  | some (Ty.base BaseType.bool) => some (decBool n)
  | some (Ty.base BaseType.int) => some (Val.vint n)
  | some (Ty.base BaseType.float) => some (Val.vfloat n)
  | some (Ty.enum BaseType.str) => some (decEnum n)
  | _ => some (Val.vint n)

/-- The concrete encoder (inverse of the decoder on the domains). -/
def encode : VarName -> Val -> Option SMTVal := fun x v =>
  match Γ x, v with
  | some (Ty.base BaseType.bool), Val.vbool true => some 1
  | some (Ty.base BaseType.bool), Val.vbool false => some 0
  | some (Ty.base BaseType.int), Val.vint k => some k
  | some (Ty.base BaseType.float), Val.vfloat r => some r
  | some (Ty.enum BaseType.str), v => (idx v).map Int.ofNat
  | _, _ => none

theorem eq_bool (n i : SMTVal) (b : Bool)
    (hi : encodeValForAtom (Val.vbool b) idx = some i) :
    (decBool n == Val.vbool b) = (n == i) := by
  cases b <;> simp [encodeValForAtom, encodeValDirect] at hi <;> subst hi <;>
    unfold decBool <;> split_ifs <;> simp_all [BEq.beq, valBeq]

theorem eq_enum (n i : SMTVal) (s : String)
    (hi : encodeValForAtom (Val.vstr s) idx = some i) :
    (decEnum n == Val.vstr s) = (n == i) := by
  by_cases ha : s = "a"
  · subst ha
    simp [encodeValForAtom, encodeValDirect, idx] at hi
    subst hi
    unfold decEnum; split_ifs <;> simp_all [BEq.beq, valBeq]
  · by_cases hb : s = "b"
    · subst hb
      simp [encodeValForAtom, encodeValDirect, idx] at hi
      subst hi
      unfold decEnum; split_ifs <;> simp_all [BEq.beq, valBeq]
    · simp [encodeValForAtom, encodeValDirect, idx, ha, hb] at hi

/-- The decoder is well-formed for the example context. -/
theorem wellFormed : WellFormedDecode Γ decode idx where
  definedness := by
    intro x n
    unfold decode
    split <;> simp
  numeric := by
    intro x n v hv m hm
    unfold decode at hv
    split at hv <;> simp at hv <;> subst hv <;>
      first
      | (unfold decBool at hm; split_ifs at hm <;> simp_all [Val.toInt?])
      | (unfold decEnum at hm; split_ifs at hm <;> simp_all [Val.toInt?])
      | simp_all [Val.toInt?]
  equality := by
    intro x τ n v i cv hΓ hv hi hd
    unfold decode at hd
    rw [hΓ] at hd
    have key : τ = Ty.base BaseType.bool ∨ τ = Ty.base BaseType.int ∨
        τ = Ty.base BaseType.float ∨ τ = Ty.enum BaseType.str := by
      unfold Γ at hΓ; split at hΓ <;> simp_all
    rcases key with rfl | rfl | rfl | rfl
    · cases hv with
      | vbool b =>
        simp at hd; subst hd; exact eq_bool n i b hi
    · cases hv with
      | vint k =>
        simp at hd; subst hd
        simp [encodeValForAtom, encodeValDirect] at hi; subst hi
        simp [BEq.beq, valBeq]
    · cases hv with
      | vfloat k =>
        simp at hd; subst hd
        simp [encodeValForAtom, encodeValDirect] at hi; subst hi
        simp [BEq.beq, valBeq]
    · cases hv with
      | vstr s =>
        simp at hd; subst hd; exact eq_enum n i s hi

/-- Domain roundtrip: decoding the encoding of a domain value returns it. -/
theorem roundtrip : DomainRoundtrip inDom decode encode := by
  intro x v hd
  simp only [inDom] at hd
  unfold dom at hd
  split at hd <;> simp at hd <;> rcases hd with rfl | rfl | rfl | rfl <;>
    simp [encode, decode, Γ, decBool, decEnum, idx]

theorem encode_total : ∀ x v, inDom x v → ∃ n, encode x v = some n := by
  intro x v hd
  have h := roundtrip x v hd
  cases he : encode x v with
  | none => simp [he] at h
  | some n => exact ⟨n, rfl⟩

/-- A formula that uses every variable of the example module. -/
def φ : Formula :=
  Formula.and (Formula.atom (Atom.eq "b" (Val.vbool true)))
    (Formula.and (Formula.atom (Atom.eq "b1" (Val.vbool true)))
      (Formula.and (Formula.atom (Atom.geq "n" 0))
        (Formula.and (Formula.atom (Atom.leq "f" 10))
          (Formula.and (Formula.atom (Atom.neq "b" (Val.vbool false)))
            (Formula.atom (Atom.mem "mode" [Val.vstr "a", Val.vstr "b"]))))))

theorem φ_typed : FormulaWellTyped Γ φ := by
  unfold φ
  refine FormulaWellTyped.tAnd _ _ _ (FormulaWellTyped.tAtom _ _ ?_) ?_
  · exact AtomWellTyped.tEq _ _ _ (Ty.base BaseType.bool) rfl rfl (HasValType.vbool _)
  refine FormulaWellTyped.tAnd _ _ _ (FormulaWellTyped.tAtom _ _ ?_) ?_
  · exact AtomWellTyped.tEq _ _ _ (Ty.base BaseType.bool) rfl rfl (HasValType.vbool _)
  refine FormulaWellTyped.tAnd _ _ _ (FormulaWellTyped.tAtom _ _ ?_) ?_
  · exact AtomWellTyped.tGeq _ _ _ (Ty.base BaseType.int) rfl rfl rfl
  refine FormulaWellTyped.tAnd _ _ _ (FormulaWellTyped.tAtom _ _ ?_) ?_
  · exact AtomWellTyped.tLeq _ _ _ (Ty.base BaseType.float) rfl rfl rfl
  refine FormulaWellTyped.tAnd _ _ _ (FormulaWellTyped.tAtom _ _ ?_) ?_
  · exact AtomWellTyped.tNeq _ _ _ (Ty.base BaseType.bool) rfl rfl (HasValType.vbool _)
  refine FormulaWellTyped.tAtom _ _ ?_
  refine AtomWellTyped.tMem _ _ _ (Ty.enum BaseType.str) rfl rfl ?_
  intro v hv
  simp at hv
  rcases hv with rfl | rfl <;> exact HasValType.vstr _

theorem φ_numeric : FormulaNumericInvariant decode φ := by
  simp only [φ, FormulaNumericInvariant, AtomNumericInvariant, and_true, true_and]
  constructor
  · intro n cv h
    simp [decode, Γ] at h; subst h; simp [Val.toInt?]
  · intro n cv h
    simp [decode, Γ] at h; subst h; simp [Val.toInt?]

theorem φ_encodes : ∃ ψ, encodeFormula φ P idx = some ψ :=
  ⟨_, by simp [φ, encodeFormula, encodeAtom, encodeValForAtom, encodeValDirect, idx]; rfl⟩

/-- `smt_encoding_soundness` applies to the example: its hypotheses are met. -/
theorem soundness_applies (m : SMTModel) (hm : ModelDefinedOn m φ) :
    ∃ ψ, encodeFormula φ P idx = some ψ ∧
      (evalSMT ψ m = some true ↔ evalFormula φ (decodeModel m decode) = some true) := by
  obtain ⟨ψ, hψ⟩ := φ_encodes
  exact ⟨ψ, hψ, smt_encoding_soundness φ P (by decide) idx Γ m decode wellFormed hm
    φ_numeric φ_typed ψ hψ⟩

/-- `satisfiability_preservation` applies to the example. -/
theorem satisfiability_applies :
    ∃ ψ, encodeFormula φ P idx = some ψ ∧
      ((∃ c : Config, ConfigInDomainOn inDom φ c ∧ evalFormula φ c = some true) ↔
       (∃ m : SMTModel, ModelDefinedOn m φ ∧ ModelInDomainOn inDom decode φ m ∧
          evalSMT ψ m = some true)) := by
  obtain ⟨ψ, hψ⟩ := φ_encodes
  exact ⟨ψ, hψ, satisfiability_preservation φ P (by decide) idx Γ decode wellFormed
    φ_numeric φ_typed inDom encode roundtrip encode_total ψ hψ⟩

/-- The old, untyped equality correspondence (the pre-repair hypothesis) is refuted for
    this decoder, as the review found; the typed one (`wellFormed`) holds. -/
theorem untyped_equality_refuted : ¬ (∀ x n v i cv, encodeValForAtom v idx = some i → decode x n = some cv →
    (cv == v) = (n == i)) := by
  intro h
  have h1 := h "b" 1 (Val.vbool true) 1 (Val.vbool true) (by simp [encodeValForAtom, encodeValDirect])
    (by simp [decode, Γ, decBool])
  have h2 := h "b" 1 (Val.vint 1) 1 (Val.vbool true) (by simp [encodeValForAtom, encodeValDirect])
    (by simp [decode, Γ, decBool])
  simp [BEq.beq, valBeq] at h1 h2

end SMTWitness
end TVL
