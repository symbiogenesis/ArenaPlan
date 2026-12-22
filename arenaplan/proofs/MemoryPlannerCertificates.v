(* SPDX-License-Identifier: Apache-2.0 *)
(* =========================================================================
   MemoryPlannerCertificates.v
   Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.

   Bidirectional finite one-hot encoding for optional host LRAT placement
   certificates.

   A row represents one finite placement domain or the finite domain of height
   vectors. At-least-one and at-most-one clauses select a value in every row,
   and negative binary clauses forbid incompatible selections (extent overlap,
   aliases, and height bounds), with a distinct DIMACS variable per `(row, value)`
   cell. `finite_encoding_equivalent` proves equivalence between the finite
   constraint model (`legal_selection`) and one-hot Boolean clause satisfaction
   (`encoded_sat`), supplying the completeness direction needed to transfer an
   LRAT refutation back to absence of a valid finite selection.

   Scope and obligations:
   - Python domain extraction, integer serialization, cell-to-DIMACS numbering,
     physical lifetime extraction, and native checker I/O (upstream `lrat_isa`)
     remain outside this model. These optional host experiments do not amend
     R-05-104 or R-05-105 production optimizer policy.
   - R-08-014 supplies the interference obligation represented by forbidden
     pairs; R-08-012d motivates the stated objective. R-05-163, R-05-165, and
     R-05-166 are witnessed by a legal selection, its one-hot encoding, and a
     rejected overlapping Boolean assignment.
   ========================================================================= *)

From Stdlib Require Import Bool List Arith Lia.
Import ListNotations.

Definition Cell := (nat * nat)%type.
Definition Domains := nat -> list nat.
Definition Assignment := nat -> nat -> bool.
Definition Selection := nat -> nat.

Definition well_formed_pairs (rows : nat) (forbidden : list (Cell * Cell)) : Prop :=
  forall a b, In (a, b) forbidden -> fst a < rows /\ fst b < rows.

Definition legal_selection (rows : nat) (domains : Domains)
  (forbidden : list (Cell * Cell)) (selected : Selection) : Prop :=
  (forall row, row < rows -> In (selected row) (domains row)) /\
  (forall a b, In (a, b) forbidden ->
    ~ (selected (fst a) = snd a /\ selected (fst b) = snd b)).

(* These are precisely the three clause families' Boolean satisfaction clauses:
   a positive disjunction; negative pair clauses within a row; forbidden pairs.
   The serialized DIMACS emitter is not identified with this definition by fiat. *)
Definition encoded_sat (rows : nat) (domains : Domains)
  (forbidden : list (Cell * Cell)) (assignment : Assignment) : Prop :=
  (forall row, row < rows -> exists value,
    In value (domains row) /\ assignment row value = true) /\
  (forall row a b, row < rows -> In a (domains row) -> In b (domains row) ->
    a <> b -> assignment row a = false \/ assignment row b = false) /\
  (forall a b, In (a, b) forbidden ->
    assignment (fst a) (snd a) = false \/ assignment (fst b) (snd b) = false).

Definition encode_selection (selected : Selection) : Assignment :=
  fun row value => selected row =? value.

Theorem legal_selection_has_encoded_witness : forall rows domains forbidden selected,
  legal_selection rows domains forbidden selected ->
  encoded_sat rows domains forbidden (encode_selection selected).
Proof.
  intros rows domains forbidden selected [HD HP].
  unfold encoded_sat, encode_selection. split; [| split].
  - intros row HR. exists (selected row). split; [now apply HD | apply Nat.eqb_refl].
  - intros row a b _ _ _ HNE.
    destruct (selected row =? a) eqn:EA; [right | now left].
    apply Nat.eqb_neq. apply Nat.eqb_eq in EA. congruence.
  - intros a b HAB. specialize (HP a b HAB).
    destruct (selected (fst a) =? snd a) eqn:EA; [right | now left].
    apply Nat.eqb_neq. apply Nat.eqb_eq in EA. tauto.
Qed.

Definition decode_row (domain : list nat) (assignment : nat -> bool) : nat :=
  if find assignment domain is Some value then value else 0.

Lemma decode_row_present : forall domain assignment,
  (exists value, In value domain /\ assignment value = true) ->
  In (decode_row domain assignment) domain /\
  assignment (decode_row domain assignment) = true.
Proof.
  intros domain assignment [value [HD HA]]. unfold decode_row.
  destruct (find assignment domain) as [chosen |] eqn:HF.
  - now apply find_some.
  - rewrite (find_none _ _ HF value HD) in HA. discriminate.
Qed.

Definition decode_assignment (domains : Domains) (assignment : Assignment) : Selection :=
  fun row => decode_row (domains row) (assignment row).

Theorem encoded_witness_decodes_safely : forall rows domains forbidden assignment,
  well_formed_pairs rows forbidden -> encoded_sat rows domains forbidden assignment ->
  legal_selection rows domains forbidden (decode_assignment domains assignment).
Proof.
  intros rows domains forbidden assignment HW [HE [_ HP]].
  assert (HD : forall row, row < rows ->
    In (decode_assignment domains assignment row) (domains row) /\
    assignment row (decode_assignment domains assignment row) = true).
  { intros row HR. apply decode_row_present. apply HE. exact HR. }
  split.
  - intros row HR. apply (HD row HR).
  - intros a b HAB [EA EB]. destruct (HW a b HAB) as [HA HB].
    destruct (HD (fst a) HA) as [_ TA]. destruct (HD (fst b) HB) as [_ TB].
    destruct (HP a b HAB); congruence.
Qed.

Theorem finite_encoding_equivalent : forall rows domains forbidden,
  well_formed_pairs rows forbidden ->
  ((exists selected, legal_selection rows domains forbidden selected) <->
   (exists assignment, encoded_sat rows domains forbidden assignment)).
Proof.
  intros rows domains forbidden HW. split.
  - intros [selected HL]. exists (encode_selection selected).
    apply legal_selection_has_encoded_witness. exact HL.
  - intros [assignment HS]. exists (decode_assignment domains assignment).
    apply encoded_witness_decodes_safely; assumption.
Qed.

Theorem unsat_excludes_every_legal_selection : forall rows domains forbidden,
  ~ (exists assignment, encoded_sat rows domains forbidden assignment) ->
  ~ (exists selected, legal_selection rows domains forbidden selected).
Proof.
  intros rows domains forbidden HU [selected HS]. apply HU.
  exists (encode_selection selected). apply legal_selection_has_encoded_witness. exact HS.
Qed.

(* The upstream-model coverage premise is stated explicitly. A decoder theorem
   cannot replace it: every smaller legal layout must have an encoded witness. *)
Theorem optimum_requires_encoding_completeness :
  forall (Layout : Type) (valid : Layout -> Prop) (cost : Layout -> nat)
         rows domains forbidden (candidate : Layout),
  valid candidate ->
  (forall layout, valid layout -> cost layout < cost candidate ->
    exists selected, legal_selection rows domains forbidden selected) ->
  ~ (exists assignment, encoded_sat rows domains forbidden assignment) ->
  valid candidate /\ forall layout, valid layout -> cost candidate <= cost layout.
Proof.
  intros Layout valid cost rows domains forbidden candidate HC HCOV HU.
  split; [exact HC | intros layout HL]. apply Nat.nlt_ge. intros HLT.
  apply (unsat_excludes_every_legal_selection rows domains forbidden HU).
  exact (HCOV layout HL HLT).
Qed.

Definition demo_domains : Domains := fun _ => [0; 1].
Definition demo_forbidden : list (Cell * Cell) :=
  [((0, 0), (1, 0)); ((0, 1), (1, 1))].
Definition demo_selection : Selection := fun row => if row =? 0 then 0 else 1.

Example demo_selection_legal : legal_selection 2 demo_domains demo_forbidden demo_selection.
Proof.
  split.
  - intros row _. unfold demo_domains, demo_selection.
    destruct (row =? 0); [left | right; left]; reflexivity.
  - intros a b [H | [H | []]]; injection H as <- <-; intros [E0 E1]; discriminate.
Qed.

Example demo_assignment_satisfies :
  encoded_sat 2 demo_domains demo_forbidden (encode_selection demo_selection).
Proof. apply legal_selection_has_encoded_witness. exact demo_selection_legal. Qed.

Example conflicting_assignment_rejected :
  ~ encoded_sat 2 demo_domains demo_forbidden (fun _ value => value =? 0).
Proof.
  intros [_ [_ HP]].
  destruct (HP (0, 0) (1, 0) (in_eq _ _)) as [H | H]; discriminate H.
Qed.
