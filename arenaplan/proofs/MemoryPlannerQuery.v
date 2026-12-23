(* SPDX-License-Identifier: Apache-2.0 *)
(* Independent, finite replay of small, concrete SAT queries. The input
   is the actual numbered formula and the variable-to-placement table.
   Row domains and byte heights below are independent of the SAT encoder. *)
From Stdlib Require Import List NArith DecimalString String Ascii Lia.
Require Import MemoryPlannerPlacement.
Import ListNotations.
Local Open Scope N_scope.
Local Open Scope list_scope.
Local Open Scope bool_scope.

(* Deliberately enumerate even misaligned or reserved starts. Filtering by
   the proved placement predicate keeps this oracle separate from encoding. *)
Definition domain (i : Instance) (b : Buffer) :=
  flat_map (fun p =>
    map (fun k => row (buffer_id b) (pool_id p) (N.of_nat k))
        (seq 0 (S (N.to_nat (capacity p))))) (pools i).

Fixpoint layouts (i : Instance) (bs : list Buffer) : list (list Row) :=
  match bs with
  | [] => [[]]
  | b :: rest => flat_map (fun r => map (cons r) (layouts i rest)) (domain i b)
  end.

Lemma unique_owner : forall rs r s,
  NoDup (map owner rs) -> In r rs -> In s rs -> owner r = owner s -> r = s.
Proof.
  induction rs as [|x xs IH]; intros r s H Hr Hs E; [contradiction|].
  inversion H as [|? ? HX HT]; subst.
  destruct Hr as [<-|Hr]; destruct Hs as [<-|Hs]; auto.
  - exfalso. apply HX. rewrite E. now apply in_map.
  - exfalso. apply HX. rewrite <- E. now apply in_map.
Qed.

Lemma domain_covers : forall i rs b r, legal i rs ->
  In b (buffers i) -> In r rs -> owner r = buffer_id b -> In r (domain i b).
Proof.
  intros i rs b r [Huniq [_ [Hloc _]]] Hb Hr E.
  destruct (Hloc b Hb) as [s [Hs [Es [_ [_ [_ [_ [Hp _]]]]]]]].
  assert (r = s) by (apply (unique_owner rs); auto; congruence). subst s.
  destruct Hp as [p [Hin [Hid [Hcap _]]]].
  unfold domain. apply in_flat_map. exists p. split; [assumption|].
  apply in_map_iff. exists (N.to_nat (offset r)). split.
  - rewrite N2Nat.id, <- E, Hid. now destruct r.
  - apply in_seq. lia.
Qed.

(* Canonical layout lists follow the original buffer order, as in SAT decoding. *)
Lemma layouts_cover : forall i rs, legal i rs ->
  map owner rs = map buffer_id (buffers i) -> In rs (layouts i (buffers i)).
Proof.
  intros i rs H E.
  assert (cover : forall bs xs, incl bs (buffers i) -> incl xs rs ->
                  map owner xs = map buffer_id bs -> In xs (layouts i bs)).
  { induction bs as [|b bs IH]; intros [|x xs] Hb Hx Hmap; try discriminate.
    - now left.
    - injection Hmap as Heq Htail. simpl. apply in_flat_map.
      exists x. split.
      + apply (domain_covers i rs); auto; [apply Hb | apply Hx]; now left.
      + apply in_map. apply IH; auto.
        * intros y Hy. apply Hb. now right.
        * intros y Hy. apply Hx. now right. }
  apply cover; auto using incl_refl.
Qed.

Definition height (i : Instance) (rs : list Row) (p : Pool) :=
  let floor := fold_right N.max 0 (map (@snd N N) (reserved p)) in
  fold_right N.max floor
    (flat_map (fun b => map (fun r =>
       if (owner r =? buffer_id b)%N && (arena r =? pool_id p)%N && negb (size b =? 0)%N
       then offset r + size b else 0) rs) (buffers i)).

Definition Literal := (bool * N)%type. (* polarity and one-based number *)
Definition Formula := list (list Literal).
Record Query := query {
  limits : list (N * N);
  (* A strict upper bound encodes inclusive -1 by 0 and inclusive k by k+1. *)
  threshold : option N;
  variables : nat;
  clauses : Formula;
  cells : list (N * Row)
}.

Definition permitted (i : Instance) (q : Query) (rs : list Row) :=
  legal i rs /\
  map owner rs = map buffer_id (buffers i) /\
  every (pools i) (fun p => some (limits q) (fun cap =>
    fst cap = pool_id p /\ height i rs p <= snd cap /\ snd cap <= capacity p)) /\
  (threshold q = None \/
    N.succ (fold_right N.add 0 (map (height i rs) (pools i))) <=
      match threshold q with Some k => k | None => 0 end).

Definition decode (q : Query) (bits : list bool) :=
  map (@snd N Row) (filter (fun cell =>
    nth (Nat.pred (N.to_nat (fst cell))) bits false) (cells q)).

Definition satisfies (q : Query) (bits : list bool) :=
  every (clauses q) (fun clause => some clause (fun lit =>
    nth (Nat.pred (N.to_nat (snd lit))) bits false = fst lit)).

Fixpoint valuations (n : nat) : list (list bool) :=
  match n with
  | O => [[]]
  | S k => map (cons false) (valuations k) ++ map (cons true) (valuations k)
  end.

Lemma valuations_exact : forall n bits,
  In bits (valuations n) <-> List.length bits = n.
Proof.
  induction n as [|n IH]; intro bits.
  - destruct bits; simpl; intuition discriminate.
  - cbn [valuations]. rewrite in_app_iff, !in_map_iff. split.
    + intros [[xs [<- H]]|[xs [<- H]]]; simpl; now rewrite (proj1 (IH xs) H).
    + destruct bits as [|[|] xs]; intro H; try discriminate; injection H as H.
      * right. exists xs. split; [reflexivity|now apply IH].
      * left. exists xs. split; [reflexivity|now apply IH].
Qed.

Definition numbered (q : Query) :=
  every (clauses q) (fun clause => every clause (fun lit =>
    1 <= snd lit /\ snd lit <= N.of_nat (variables q))) /\
  every (cells q) (fun cell => 1 <= fst cell /\ fst cell <= N.of_nat (variables q)).

Definition finite_checks (i : Instance) (q : Query) :=
  numbered q /\
  every (valuations (variables q)) (fun bits =>
    satisfies q bits -> permitted i q (decode q bits)) /\
  every (layouts i (buffers i)) (fun rs =>
    permitted i q rs -> some (valuations (variables q)) (fun bits =>
      satisfies q bits /\ decode q bits = rs)).

Definition row_eq (r s : Row) : Dec (r = s).
Proof. unfold Dec. decide equality; apply N.eq_dec. Defined.

Definition decide_permitted (i : Instance) (q : Query) (rs : list Row) :
    Dec (permitted i q rs).
Proof.
  unfold permitted. apply dec_and; [apply decide_legal|].
  apply dec_and; [apply (list_eq_dec N.eq_dec)|]. decide_formula.
Defined.

Definition decide_checks (i : Instance) (q : Query) : Dec (finite_checks i q).
Proof.
  unfold finite_checks, numbered, satisfies.
  repeat first [ apply decide_permitted | apply Bool.bool_dec | apply (list_eq_dec row_eq)
               | apply dec_and | apply dec_le | apply dec_implies
               | apply dec_every; intro | apply dec_some; intro ].
Defined.

(* Canonical ASCII bytes, including spaces, empty clauses and final LF. *)
Fixpoint ascii_bytes (s : string) : list N :=
  match s with
  | EmptyString => []
  | String c rest => N_of_ascii c :: ascii_bytes rest
  end.

Definition decimal (n : N) := ascii_bytes (NilZero.string_of_uint (N.to_uint n)).
Definition emit_literal (l : Literal) :=
  (if fst l then [] else [45]) ++ decimal (snd l) ++ [32].
Definition emit_clause (c : list Literal) := flat_map emit_literal c ++ [48; 10].
Definition dimacs (q : Query) :=
  [112; 32; 99; 110; 102; 32] ++ decimal (N.of_nat (variables q)) ++ [32] ++
  decimal (N.of_nat (List.length (clauses q))) ++ [10] ++ flat_map emit_clause (clauses q).

Definition verify (i : Instance) (q : Query) (bytes : list N) : bool :=
  if list_eq_dec N.eq_dec (dimacs q) bytes
  then if decide_checks i q then true else false
  else false.

Definition corresponds (i : Instance) (q : Query) (bytes : list N) :=
  dimacs q = bytes /\ numbered q /\
  (forall bits, List.length bits = variables q -> satisfies q bits ->
     permitted i q (decode q bits)) /\
  (forall rs, permitted i q rs -> exists bits,
     List.length bits = variables q /\ satisfies q bits /\ decode q bits = rs).

Theorem verify_sound : forall i q bytes,
  verify i q bytes = true -> corresponds i q bytes.
Proof.
  intros i q bytes. unfold verify.
  destruct (list_eq_dec N.eq_dec (dimacs q) bytes) as [E|]; [|discriminate].
  destruct (decide_checks i q) as [[Hnum [HS HC]]|]; [|discriminate].
  intros _. split; [exact E|]. split; [exact Hnum|]. split.
  - intros bits Hlen. apply HS. now apply valuations_exact.
  - intros rs H. pose proof H as [HL [HE _]].
    destruct (HC rs (layouts_cover i rs HL HE) H) as [bits [Hin Hbits]].
    exists bits. split; [now apply valuations_exact|assumption].
Qed.

Theorem refutation_excludes_permitted : forall i q bytes,
  corresponds i q bytes ->
  (forall bits, List.length bits = variables q -> ~ satisfies q bits) ->
  forall rs, ~ permitted i q rs.
Proof.
  intros i q bytes [_ [_ [_ HC]]] Hunsat rs H.
  destruct (HC rs H) as [bits [Hlen [HS _]]]. exact (Hunsat bits Hlen HS).
Qed.
