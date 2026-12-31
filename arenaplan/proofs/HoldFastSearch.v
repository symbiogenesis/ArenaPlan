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

Theorem padding_spec : forall cursor step, step <> 0 ->
  let pad := f_Padding cursor step in
  pad < step /\ (exists k, cursor + pad = k * step) /\
  forall n, cursor <= n * step -> cursor + pad <= n * step.
Proof.
  intros c s Hs. unfold f_Padding.
  rewrite (proj2 (Nat.eqb_neq s 0) Hs). cbn zeta.
  pose proof (Nat.div_mod c s Hs).
  pose proof (Nat.mod_upper_bound c s Hs).
  destruct (c mod s =? 0) eqn:E.
  - apply Nat.eqb_eq in E. split; [lia|]. split; [exists (c/s); nia|]. lia.
  - apply Nat.eqb_neq in E. split; [lia|]. split; [exists (c/s+1); nia|].
    intros n Hn. assert (c/s < n) by nia. nia.
Qed.

Theorem hole_spec : forall cursor size step, step <> 0 ->
  f_Grid 0 cursor step + size <= cursor + f_GuaranteedWidth size step.
Proof.
  intros c size s Hs. unfold f_GuaranteedWidth.
  destruct (padding_spec c s Hs) as [Hp [[k Hk] _]].
  destruct (grid_spec 0 c s Hs) as [_ [_ Hleast]].
  specialize (Hleast k). lia.
Qed.

Theorem grid_bound : forall demand padding largest saved,
  saved <= largest -> largest <= padding ->
  f_GridBound demand padding largest <= demand + padding - saved.
Proof. intros. unfold f_GridBound. lia. Qed.

Theorem sparse_budget : forall budget edges,
  f_Passes budget edges = budget / Nat.max 1 (2 * edges).
Proof.
  intros b e. unfold f_Passes. destruct (e =? 0) eqn:E.
  - apply Nat.eqb_eq in E. subst. rewrite Nat.mul_0_r, Nat.max_l by lia.
    symmetry. apply Nat.div_1_r.
  - apply Nat.eqb_neq in E. rewrite Nat.max_r by lia.
    rewrite Nat.div_div by lia. rewrite Nat.mul_comm. reflexivity.
Qed.

Theorem skip_block : forall base size step left right,
  step <> 0 -> base mod step = 0 ->
  let next := f_SkipBlock base size step left right in
  base <= next /\ (next + size <= left \/ right <= next) /\
  (exists k, next = k * step) /\
  forall k, base <= k * step ->
    (k * step + size <= left \/ right <= k * step) -> next <= k * step.
Proof.
  intros b z s l r Hs Hb. unfold f_SkipBlock.
  destruct (b <? r) eqn:Br, (l <? b + z) eqn:Lb;
    apply Nat.ltb_lt in Br || apply Nat.ltb_ge in Br;
    apply Nat.ltb_lt in Lb || apply Nat.ltb_ge in Lb; cbn zeta.
  { destruct (grid_spec 0 r s Hs) as [H [[k E] Least]].
    split; [lia|]. split; [lia|]. split; [exists k; lia|].
    intros n A B. apply (Least n). lia. }
  all: split; [lia|]; split; [lia|]; split; [exists (b / s); pose proof (Nat.div_mod b s Hs); nia|lia].
Qed.

Theorem subset_cost : forall free half blocks,
  f_SubsetCost free (2 * half) blocks = free * half * (1 + blocks).
Proof.
  intros. unfold f_SubsetCost.
  replace (free * (2 * half)) with (free * half * 2) by ring.
  rewrite Nat.div_mul by lia. reflexivity.
Qed.

End SearchProof.
