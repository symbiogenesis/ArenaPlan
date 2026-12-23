(* SPDX-License-Identifier: Apache-2.0 *)
(* =========================================================================
   MemoryPlannerResources.v
   Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.

   Logical credit and elapsed-bound arithmetic for preallocated component
   request slots (see
   [contracts.md](https://github.com/symbiogenesis/ArenaPlan/blob/main/docs/contracts.md)
   and [MemoryPlannerContracts.v](MemoryPlannerContracts.v)).

   Model and theorems:
   - Exact prefix credit accounting (R-08-046): `required_credit` computes the
     exact initial credit needed for a finite sequence of `Take` and `Return`
     actions, and `run_credit` executes forward. `required_credit_exact` and
     `below_requirement_fails` prove success if and only if initial credit meets
     `required_credit`; `credit_conservation`, `balanced_trace_restores_credit`,
     and `repeated_balanced_traces_fit` establish byte conservation and
     reusable-slot restoration across repeated invocations.
   - Sequential composition: `required_credit_app`,
     `required_credit_prefix_exact`, and `run_credit_prefix_exact` characterize
     sequential phases and prefix demand.
   - Elapsed-bound transport (R-11-015): `release_deadline_sound` transports
     pointwise admitted elapsed upper bounds (already accounting for preemption,
     blocking, device completion, and cleanup) through their sum.

   Scope and non-vacuity (R-05-163, R-05-165, R-05-166):
   - Physical interference (R-08-014), safe reuse separation (R-08-015), and
     containment/sweep barriers (R-08-006, R-08-007a) are checked by
     [MemoryPlannerContracts.v](MemoryPlannerContracts.v) and the host contract
     checker. Witnesses exhibit a balanced non-lexical trace, failure one byte
     below required credit, a lost return, a delayed cleanup refutation, and
     serial versus overlapping traces with equal totals but distinct peaks.
   ========================================================================= *)

From Stdlib Require Import List NArith Lia.
Import ListNotations.

(* Byte and time amounts are arbitrary-precision binary naturals. Only
   structural indices such as the number of repetitions are unary. *)
Local Open Scope N_scope.

Inductive CreditEvent := Take (bytes : N) | Return (bytes : N).

Fixpoint required_credit (events : list CreditEvent) : N :=
  match events with
  | [] => 0
  | Take n :: rest => n + required_credit rest
  | Return n :: rest => required_credit rest - n
  end.

Fixpoint run_credit (events : list CreditEvent) (credit : N) : option N :=
  match events with
  | [] => Some credit
  | Take n :: rest =>
      if n <=? credit then run_credit rest (credit - n) else None
  | Return n :: rest => run_credit rest (credit + n)
  end.

Theorem required_credit_exact : forall events credit,
  (exists final, run_credit events credit = Some final) <-> required_credit events <= credit.
Proof.
  induction events as [| event rest IH]; intro credit.
  - simpl. split; [lia | intro H; eexists; reflexivity].
  - destruct event as [n | n]; cbn [run_credit required_credit].
    + destruct (n <=? credit) eqn:HC.
      * apply N.leb_le in HC. rewrite IH. lia.
      * apply N.leb_gt in HC. split.
        -- intros [final H]. discriminate.
        -- lia.
    + rewrite IH. lia.
Qed.

Theorem below_requirement_fails : forall events credit,
  credit < required_credit events -> run_credit events credit = None.
Proof.
  intros events credit H. destruct (run_credit events credit) as [final |] eqn:HR; auto.
  assert (required_credit events <= credit).
  { apply required_credit_exact. exists final. exact HR. }
  lia.
Qed.

Fixpoint taken (events : list CreditEvent) : N :=
  match events with
  | [] => 0
  | Take n :: rest => n + taken rest
  | Return _ :: rest => taken rest
  end.

Fixpoint returned (events : list CreditEvent) : N :=
  match events with
  | [] => 0
  | Take _ :: rest => returned rest
  | Return n :: rest => n + returned rest
  end.

(* The first phase's final balance adjusts the second phase's requirement.
   Natural subtraction is intentional: surplus returned credit can fund all
   of the second phase, but cannot remove the first phase's own peak. *)
Theorem required_credit_app : forall first second,
  required_credit (first ++ second) =
  N.max (required_credit first)
          (required_credit second + taken first - returned first).
Proof.
  induction first as [| event rest IH]; intros second.
  - cbn [app required_credit taken returned]. lia.
  - destruct event as [n | n]; cbn [app required_credit taken returned];
      rewrite IH; lia.
Qed.

Corollary balanced_prefix_composes_by_max : forall first second,
  taken first = returned first ->
  required_credit (first ++ second) =
  N.max (required_credit first) (required_credit second).
Proof.
  intros first second HB. rewrite required_credit_app, HB.
  replace (required_credit second + returned first - returned first)
    with (required_credit second) by lia.
  reflexivity.
Qed.

Theorem credit_conservation : forall events initial final,
  run_credit events initial = Some final ->
  final + taken events = initial + returned events.
Proof.
  induction events as [| event rest IH]; intros initial final HR.
  - simpl in HR |- *. congruence.
  - destruct event as [n | n]; cbn [run_credit] in HR.
    + destruct (n <=? initial) eqn:HC; try discriminate.
      apply N.leb_le in HC. apply IH in HR. cbn [taken returned]. lia.
    + apply IH in HR. cbn [taken returned]. lia.
Qed.

(* A prefix includes the empty prefix and the whole trace. Returned credit
   remains a protocol fact here, with identity and safe-reuse checks outside
   this arithmetic model. No balance hypothesis is needed. *)
Theorem required_credit_prefix_exact : forall events initial,
  required_credit events <= initial <->
  (forall prefix suffix, events = prefix ++ suffix ->
    taken prefix <= initial + returned prefix).
Proof.
  intros events initial. split.
  - intros HC prefix suffix HE.
    assert (HP : required_credit prefix <= initial).
    { rewrite HE, required_credit_app in HC.
      pose proof (N.le_max_l (required_credit prefix)
        (required_credit suffix + taken prefix - returned prefix)). lia. }
    apply required_credit_exact in HP. destruct HP as [final HR].
    pose proof (credit_conservation prefix initial final HR). lia.
  - revert initial. induction events as [| event rest IH]; intros initial HP.
    + cbn [required_credit]. lia.
    + destruct event as [n | n]; cbn [required_credit].
      * assert (HN : n <= initial).
        { specialize (HP [Take n] rest eq_refl). cbn [taken returned] in HP. lia. }
        assert (HR : required_credit rest <= initial - n).
        { apply IH. intros prefix suffix HE.
          assert (HC : Take n :: rest = (Take n :: prefix) ++ suffix).
          { cbn [app]. now rewrite HE. }
          specialize (HP (Take n :: prefix) suffix HC).
          cbn [taken returned] in HP. lia. }
        lia.
      * assert (HR : required_credit rest <= initial + n).
        { apply IH. intros prefix suffix HE.
          assert (HC : Return n :: rest = (Return n :: prefix) ++ suffix).
          { cbn [app]. now rewrite HE. }
          specialize (HP (Return n :: prefix) suffix HC).
          cbn [taken returned] in HP. lia. }
        lia.
Qed.

Corollary run_credit_prefix_exact : forall events initial,
  (exists final, run_credit events initial = Some final) <->
  (forall prefix suffix, events = prefix ++ suffix ->
    taken prefix <= initial + returned prefix).
Proof.
  intros events initial. rewrite required_credit_exact.
  apply required_credit_prefix_exact.
Qed.

Theorem balanced_trace_restores_credit : forall events initial,
  taken events = returned events -> required_credit events <= initial ->
  run_credit events initial = Some initial.
Proof.
  intros events initial HB HC.
  apply required_credit_exact in HC. destruct HC as [final HR].
  pose proof (credit_conservation events initial final HR). replace final with initial in HR by lia.
  exact HR.
Qed.

Lemma run_credit_app : forall first second initial intermediate,
  run_credit first initial = Some intermediate ->
  run_credit (first ++ second) initial = run_credit second intermediate.
Proof.
  induction first as [| event rest IH]; intros second initial intermediate HR.
  - simpl in HR |- *. congruence.
  - destruct event as [n | n]; cbn [run_credit] in HR; cbn [app run_credit].
    + destruct (n <=? initial) eqn:HC; try discriminate. apply IH. exact HR.
    + apply IH. exact HR.
Qed.

Theorem repeated_balanced_traces_fit : forall events initial repetitions,
  taken events = returned events -> required_credit events <= initial ->
  run_credit (concat (repeat events repetitions)) initial = Some initial.
Proof.
  intros events initial repetitions HB HC. induction repetitions as [| count IH].
  - reflexivity.
  - simpl. rewrite (run_credit_app events (concat (repeat events count)) initial initial)
      by (apply balanced_trace_restores_credit; assumption).
    exact IH.
Qed.

Definition partial_credit_spec (events : list CreditEvent) (initial : N)
  (result : option N) : Prop :=
  result = None \/ exists final, result = Some final /\
                                final + taken events = initial + returned events.

Theorem resource_aware_refines_partial : forall events initial,
  required_credit events <= initial ->
  partial_credit_spec events initial (run_credit events initial) /\
  run_credit events initial <> None.
Proof.
  intros events initial HC. apply required_credit_exact in HC.
  destruct HC as [final HR]. split.
  - right. exists final. split; [exact HR | eapply credit_conservation; exact HR].
  - rewrite HR. discriminate.
Qed.

Fixpoint sum_ticks (bounds : list N) : N :=
  match bounds with
  | [] => 0
  | bound :: rest => bound + sum_ticks rest
  end.

Theorem elapsed_bounds_sum : forall actual bounds,
  Forall2 N.le actual bounds -> sum_ticks actual <= sum_ticks bounds.
Proof.
  intros actual bounds H. induction H; simpl; lia.
Qed.

Theorem release_deadline_sound : forall actual bounds deadline,
  Forall2 N.le actual bounds -> sum_ticks bounds <= deadline ->
  sum_ticks actual <= deadline.
Proof. intros actual bounds deadline H H0. pose proof (elapsed_bounds_sum actual bounds H). lia. Qed.

Definition nonlexical_trace : list CreditEvent :=
  [Take 4; Take 3; Return 4; Take 2; Return 3; Return 2].

Example crossing_credit_requirement : required_credit nonlexical_trace = 7.
Proof. reflexivity. Qed.

Example enough_credit_guarantees_success : run_credit nonlexical_trace 7 = Some 7.
Proof. reflexivity. Qed.

Example insufficient_credit_rejected : run_credit nonlexical_trace 6 = None.
Proof. reflexivity. Qed.

Example lost_obligation_is_not_restored : run_credit [Take 4; Take 3; Return 3] 7 = Some 3.
Proof. reflexivity. Qed.

Definition serial_trace : list CreditEvent := [Take 4; Return 4; Take 3; Return 3].
Definition overlapping_trace : list CreditEvent := [Take 4; Take 3; Return 4; Return 3].

Example equal_totals_have_different_prefix_requirements :
  taken serial_trace = taken overlapping_trace /\
  returned serial_trace = returned overlapping_trace /\
  taken serial_trace = returned serial_trace /\
  required_credit serial_trace = 4 /\ required_credit overlapping_trace = 7.
Proof. repeat split; reflexivity. Qed.

Example balanced_phases_reuse_the_larger_requirement :
  required_credit ([Take 4; Return 4] ++ [Take 3; Return 3]) =
  N.max (required_credit [Take 4; Return 4])
          (required_credit [Take 3; Return 3]).
Proof. apply balanced_prefix_composes_by_max. reflexivity. Qed.

Example an_unbalanced_first_phase_cannot_use_the_plain_maximum :
  required_credit ([Take 4] ++ [Take 3; Return 4; Return 3]) = 7 /\
  N.max (required_credit [Take 4])
          (required_credit [Take 3; Return 4; Return 3]) = 4.
Proof. split; reflexivity. Qed.

Example serial_prefixes_fit_four :
  forall prefix suffix, serial_trace = prefix ++ suffix ->
    taken prefix <= 4 + returned prefix.
Proof. apply required_credit_prefix_exact. reflexivity. Qed.

Example overlapping_prefix_exceeds_six :
  overlapping_trace = [Take 4; Take 3] ++ [Return 4; Return 3] /\
  ~ (taken [Take 4; Take 3] <= 6 + returned [Take 4; Take 3]).
Proof. split; [reflexivity | cbn [taken returned]; lia]. Qed.

Example equal_final_credit_does_not_equalize_peaks :
  run_credit serial_trace 7 = Some 7 /\
  run_credit overlapping_trace 7 = Some 7 /\
  run_credit overlapping_trace 6 = None.
Proof. repeat split; reflexivity. Qed.

Theorem balanced_trace_can_require_any_credit : forall n,
  taken [Take n; Return n] = returned [Take n; Return n] /\
  required_credit [Take n; Return n] = n.
Proof. intro n. cbn [taken returned required_credit]. lia. Qed.

Corollary final_balance_has_no_uniform_credit_bound : forall bound,
  exists events, taken events = returned events /\ bound < required_credit events.
Proof.
  intro bound. exists [Take (N.succ bound); Return (N.succ bound)].
  destruct (balanced_trace_can_require_any_credit (N.succ bound)) as [HB HR].
  split; [exact HB | rewrite HR; lia].
Qed.

Example cleanup_bound_satisfied : Forall2 N.le [1; 3; 1; 2; 1] [1; 4; 2; 2; 1] /\
                                  sum_ticks [1; 4; 2; 2; 1] <= 10.
Proof.
  split.
  - repeat (apply Forall2_cons; [lia |]). apply Forall2_nil.
  - reflexivity.
Qed.

Example delayed_cleanup_refuted : ~ (sum_ticks [1; 5; 2; 2; 1] <= 10).
Proof. simpl. lia. Qed.

(* Retain exact byte and tick units at realistic magnitudes. *)
Example mib_slot_full :
  run_credit [Take 4194304; Return 4194304; Take 3145728; Return 3145728]
             4194304 = Some 4194304.
Proof. reflexivity. Qed.

Example mib_slot_one_byte_over :
  run_credit [Take 4194304; Return 4194304] 4194303 = None.
Proof. reflexivity. Qed.

Example one_tick_over :
  ~ (sum_ticks [1000000; 1000000; 4000001; 2000000; 2000000; 1000000] <= 11000000).
Proof. apply N.nle_gt. reflexivity. Qed.
