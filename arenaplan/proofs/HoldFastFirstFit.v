(* SPDX-License-Identifier: Apache-2.0 *)
(* FirstFitSource is translated from the candidate's HoldFast source at replay. *)
From Stdlib Require Import Bool.Bool Arith.PeanoNat Lists.List Sorting.Sorted Lia.
Require Import FirstFitSource.
Import HoldFast_FirstFit ListNotations.

Module FirstFitProof.

Theorem fits_spec : forall pos size step cap,
  f_Fits pos size step cap = true <->
  0 < size /\ step <> 0 /\ pos mod step = 0 /\ pos + size <= cap.
Proof.
  intros. change (f_Fits pos size step cap) with
    ((0 <? size) && negb (step =? 0) && (pos mod step =? 0) && (pos + size <=? cap)).
  rewrite !andb_true_iff, Nat.ltb_lt, negb_true_iff, Nat.eqb_neq, Nat.eqb_eq, Nat.leb_le.
  tauto.
Qed.

Lemma round_up : forall r a, a <> 0 ->
  let p := if r mod a =? 0 then r else (r / a + 1) * a in
  r <= p < r + a /\ p mod a = 0 /\
  forall q, r <= q -> q mod a = 0 -> p <= q.
Proof.
  intros r a Ha. destruct (r mod a =? 0) eqn:Hrem.
  - apply Nat.eqb_eq in Hrem. cbn zeta. split; [lia|]. split; [exact Hrem|]. auto.
  - apply Nat.eqb_neq in Hrem. cbn zeta.
    pose proof (Nat.div_mod r a Ha).
    pose proof (Nat.mod_upper_bound r a Ha).
    split; [nia|]. split; [apply Nat.Div0.mod_mul|].
    intros q Hr Hq. pose proof (Nat.div_mod q a Ha).
    assert (r / a < q / a) by nia. nia.
Qed.

Record span := { first : nat; limit : nat; begin_at : nat; end_at : nat }.
Definition ordered (x y : span) := first x <= first y.

Record request := { size : nat; step : nat; start : nat; stop : nat }.

Definition clear (req : request) (pos : nat) (x : span) : Prop :=
  (stop req) <= begin_at x \/ end_at x <= (start req) \/ pos + (size req) <= first x \/ limit x <= pos.

Definition advance (req : request) (pos : nat) (x : span) :=
  f_Advance pos (size req) (step req) (start req) (stop req) (first x) (limit x) (begin_at x) (end_at x).

Theorem advance_spec : forall req pos x, step req <> 0 -> pos mod (step req) = 0 ->
  let next := advance req pos x in
  pos <= next /\ next mod (step req) = 0 /\ clear req next x /\
  (next = pos \/ first x < pos + (size req)) /\
  forall q, pos <= q -> q mod (step req) = 0 -> clear req q x -> next <= q.
Proof.
  intros req pos x Hstep Hp. unfold advance, clear, f_Advance. cbn zeta.
  change (if (if (if (start req) <? end_at x then begin_at x <? (stop req) else false)
             then (if pos <? limit x then first x <? pos + (size req) else false)
             else false) then (if (step req) =? 0 then false else true) else false)
    with ((((start req) <? end_at x) && (begin_at x <? (stop req))) &&
          ((pos <? limit x) && (first x <? pos + (size req))) && negb ((step req) =? 0)).
  destruct ((((start req) <? end_at x) && (begin_at x <? (stop req))) &&
            ((pos <? limit x) && (first x <? pos + (size req))) && negb ((step req) =? 0)) eqn:H.
  - rewrite !andb_true_iff, !Nat.ltb_lt in H.
    pose proof (round_up (limit x) (step req) Hstep) as (Hr & Ha & Hleast).
    repeat split; try assumption; try lia.
    intros q Hq Hmod Hclear. apply Hleast; lia.
  - rewrite !andb_false_iff, !Nat.ltb_ge, negb_false_iff, Nat.eqb_eq in H.
    repeat split; intros; lia.
Qed.

Fixpoint scan (req : request) (pos : nat) (xs : list span) :=
  match xs with
  | [] => pos
  | x :: rest => scan req (advance req pos x) rest
  end.

(* A later blocker cannot spoil an earlier gap. If a gap before x still
   fits, every blocker to its right also leaves that gap untouched. *)
Lemma preserve : forall req xs pos x, step req <> 0 ->
  pos mod (step req) = 0 -> Forall (ordered x) xs -> clear req pos x ->
  clear req (scan req pos xs) x.
Proof.
  intros req xs. induction xs as [|y ys IH]; intros pos x Hstep Hp Horder Hclear; [assumption|].
  inversion Horder as [|? ? Hxy Hys]; subst.
  destruct (advance_spec req pos y Hstep Hp) as (Hmono & Ha & _ & Hmove & _).
  apply IH; try assumption. unfold ordered in Hxy. unfold clear in *. lia.
Qed.

Theorem scan_spec : forall req xs pos, step req <> 0 ->
  StronglySorted ordered xs -> pos mod (step req) = 0 ->
  let p := scan req pos xs in
  pos <= p /\ p mod (step req) = 0 /\ Forall (clear req p) xs /\
  forall q, pos <= q -> q mod (step req) = 0 -> Forall (clear req q) xs -> p <= q.
Proof.
  intros req xs. induction xs as [|x xs IH]; intros pos Hstep Hsort Hp; cbn zeta.
  - split; [apply Nat.le_refl|].
    split; [assumption|]. split; [constructor|]. intros. assumption.
  - inversion Hsort as [|? ? Hxs Horder]; subst.
    destruct (advance_spec req pos x Hstep Hp) as (Hadvance & Ha & Hx & _ & Hmin).
    destruct (IH _ Hstep Hxs Ha) as (Hscan & Hb & Hrest & Hleast).
    cbn [scan]. split; [lia|]. split; [exact Hb|]. split.
    + constructor; [apply preserve; assumption|exact Hrest].
    + intros q Hpos Hmod Hall. inversion Hall; subst.
      apply Hleast; [apply Hmin| |]; assumption.
Qed.

Theorem fit_exists : forall req xs cap, step req <> 0 -> StronglySorted ordered xs ->
  (f_Fits (scan req 0 xs) (size req) (step req) cap = true <->
   exists q, 0 < (size req) /\ q mod (step req) = 0 /\ q + (size req) <= cap /\ Forall (clear req q) xs).
Proof.
  intros req xs cap Hstep Hsort.
  destruct (scan_spec req xs 0 Hstep Hsort (Nat.Div0.mod_0_l (step req))) as (_ & Hp & Hclear & Hmin).
  rewrite fits_spec. split.
  - intros. exists (scan req 0 xs). tauto.
  - intros (q & Hsize & Hq & Hcap & Hsafe).
    specialize (Hmin q (Nat.le_0_l q) Hq Hsafe). lia.
Qed.

(* Arithmetic used by the u64 specialization. Instantiate bound with
   2^63 - 1 and top with 2^64 - 1. Saturation maps n to min n top.
   Compiler and native ABI correspondence require separate evidence. *)
Theorem bounded_fits : forall pos n a cap top, cap < top ->
  f_Fits pos n a cap = true <->
  0 < n /\ a <> 0 /\ pos mod a = 0 /\ Nat.min (pos + n) top <= cap.
Proof. intros. rewrite fits_spec. lia. Qed.

Theorem bounded_advance : forall pos n a s t l r u v bound top,
  n <= bound -> a <= bound -> r <= bound -> bound + bound < top ->
  f_Advance pos n a s t l r u v =
  if (s <? v) && (u <? t) && ((pos <? r) && (l <? Nat.min (pos + n) top))
        && negb (a =? 0)
  then if r mod a =? 0 then r else Nat.min (Nat.min (r / a + 1) top * a) top
  else pos.
Proof.
  intros pos n a s t l r u v bound top Hn Ha Hr Htop.
  unfold f_Advance. cbn zeta.
  destruct (pos <? r) eqn:Hpos.
  - apply Nat.ltb_lt in Hpos. rewrite Nat.min_l by lia.
    destruct (a =? 0) eqn:Hz.
    + destruct (s <? v), (u <? t), (l <? pos + n); reflexivity.
    + apply Nat.eqb_neq in Hz.
      pose proof (round_up r a Hz) as (Hround & _).
      destruct (r mod a =? 0).
      * reflexivity.
      * assert (r / a + 1 <= top) by nia.
        rewrite (Nat.min_l (r / a + 1) top) by assumption.
        rewrite Nat.min_l by lia. reflexivity.
  - destruct (s <? v), (u <? t); reflexivity.
Qed.

End FirstFitProof.
