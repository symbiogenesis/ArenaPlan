(* SPDX-License-Identifier: Apache-2.0 *)
From Stdlib Require Import Arith.PeanoNat Lia setoid_ring.ArithRing.
Require Import SearchSource.
Import HoldFast_Search.

Module SearchProof.

Theorem grid_spec : forall origin cursor step, step <> 0 ->
  let p := f_Grid origin cursor step in
  cursor <= p /\ (exists k, p = origin + k * step) /\
  forall n, cursor <= origin + n * step -> p <= origin + n * step.
Proof.
  intros o c s Hs. unfold f_Grid.
  destruct (o <? c) eqn:Hoc.
  - apply Nat.ltb_lt in Hoc.
    rewrite (proj2 (Nat.eqb_neq s 0) Hs). cbn zeta.
    pose proof (Nat.div_mod (c - o + (s - 1)) s Hs).
    pose proof (Nat.mod_upper_bound (c - o + (s - 1)) s Hs).
    split; [nia|]. split; [eexists; reflexivity|].
    intros n Hn. assert ((c - o + (s - 1)) / s <= n) by nia. nia.
  - apply Nat.ltb_ge in Hoc. cbn zeta. split; [assumption|].
    split; [exists 0; lia|]. intros. lia.
Qed.

Theorem growth_spec : forall base size height,
  height + f_Growth base size height =
  if size =? 0 then height else Nat.max height (base + size).
Proof. intros. unfold f_Growth. destruct (size =? 0); lia. Qed.

Theorem half_open : forall stop tick base size left,
  (f_Released stop tick = true <-> stop <= tick) /\
  (f_Gap base size left = true <-> base + size <= left).
Proof. intros. split; apply Nat.leb_le. Qed.

Theorem priorities : forall s a d p,
  f_Pressure s d p = s^2 * (d+1) * p^4 /\
  f_Weighted s a d p = s^4 * a * (d+1)^2 * p^4 /\
  f_Sparse s a p = (2*s+a) * p^3 /\
  f_Tight s a p = (s+2*a) * p^5 /\
  (f_Large s a p = true <-> p <= 32 * (s+2*a)).
Proof.
  intros. unfold f_Pressure, f_Weighted, f_Sparse, f_Tight, f_Large.
  cbn zeta. rewrite Nat.leb_le, (Nat.mul_comm _ 32).
  cbn [Nat.pow].
  split; [ring|]. split; [ring|]. split; [ring|]. split; [ring|]. tauto.
Qed.

End SearchProof.
