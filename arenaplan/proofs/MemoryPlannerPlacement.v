(* SPDX-License-Identifier: Apache-2.0 *)
(* A decision procedure for normalized ArenaPlan instances and typed rows.
   Identifiers are interned names. Numeric values retain their original units.
   The parser checks well-formedness of the instance before translation. *)

From Stdlib Require Import List NArith.
Import ListNotations.
Local Open Scope N_scope.

Definition Span := (N * N)%type.

Record Pool := pool {
  pool_id : N;
  capacity : N;
  reserved : list Span
}.

Record Buffer := buffer {
  buffer_id : N;
  size : N;
  alignment : N;
  intervals : list Span;
  allowed_pools : list N;
  fixed_pool : option N;
  fixed_offset : option N;
  alias_of : option N;
  alias_offset : N
}.

Record Instance := instance {
  pools : list Pool;
  buffers : list Buffer;
  conflicts : list (N * N)
}.

Record Row := row { owner : N; arena : N; offset : N }.

Definition every {A} (xs : list A) (P : A -> Prop) :=
  forall x, In x xs -> P x.

Definition some {A} (xs : list A) (P : A -> Prop) :=
  exists x, In x xs /\ P x.

(* Two half-open ranges are disjoint if the intersection is empty.
   This definition also covers zero-byte extents inside a nonempty range. *)
Definition disjoint (x y : Span) :=
  N.min (snd x) (snd y) <= N.max (fst x) (fst y).

Definition extent (b : Buffer) (r : Row) : Span :=
  (offset r, offset r + size b).

Definition backing (b : Buffer) :=
  match alias_of b with None => buffer_id b | Some id => id end.

Definition coexist (i : Instance) (b c : Buffer) :=
  some (conflicts i) (fun edge =>
    (fst edge = buffer_id b /\ snd edge = buffer_id c) \/
    (fst edge = buffer_id c /\ snd edge = buffer_id b)) \/
  some (intervals b) (fun x => some (intervals c) (fun y => ~ disjoint x y)).

Definition location (i : Instance) (rs : list Row) (b : Buffer) (r : Row) :=
  owner r = buffer_id b /\
  In (arena r) (allowed_pools b) /\
  (fixed_pool b = None \/ fixed_pool b = Some (arena r)) /\
  (fixed_offset b = None \/ fixed_offset b = Some (offset r)) /\
  offset r mod alignment b = 0 /\
  some (pools i) (fun p =>
    pool_id p = arena r /\
    offset r + size b <= capacity p /\
    every (reserved p) (disjoint (extent b r))) /\
  (alias_of b = None \/
   some rs (fun root =>
     alias_of b = Some (owner root) /\ arena r = arena root /\
     offset r = offset root + alias_offset b)).

Definition separated (i : Instance) (rs : list Row) :=
  every (buffers i) (fun b => every rs (fun r => owner r = buffer_id b ->
  every (buffers i) (fun c => every rs (fun s => owner s = buffer_id c ->
    backing b <> backing c -> arena r = arena s -> coexist i b c ->
    disjoint (extent b r) (extent c s))))).

Definition legal (i : Instance) (rs : list Row) :=
  NoDup (map owner rs) /\
  every rs (fun r => some (buffers i) (fun b => owner r = buffer_id b)) /\
  every (buffers i) (fun b => some rs (location i rs b)) /\
  separated i rs.

(* Construct finite decisions directly, keeping proof objects in Prop.
   No excluded middle or solver oracle is needed. *)
Definition Dec (P : Prop) := {P} + {~ P}.

Definition dec_and {P Q} (a : Dec P) (b : Dec Q) : Dec (P /\ Q).
Proof. destruct a, b; [left | right | right | right]; tauto. Defined.

Definition dec_or {P Q} (a : Dec P) (b : Dec Q) : Dec (P \/ Q).
Proof. destruct a, b; [left | left | left | right]; tauto. Defined.

Definition dec_implies {P Q : Prop} (a : Dec P) (b : Dec Q) : Dec (P -> Q).
Proof. destruct a, b; [left | right | left | left]; tauto. Defined.

Definition dec_not {P} (a : Dec P) : Dec (~ P).
Proof. destruct a; [right | left]; tauto. Defined.

Definition dec_every {A} (xs : list A) (P : A -> Prop)
    (test : forall x, Dec (P x)) : Dec (every xs P).
Proof.
  unfold every. induction xs as [|x xs IH].
  - left. intros y H. inversion H.
  - destruct (test x) as [Hx|Hx].
    + destruct IH as [Hxs|Hxs].
      * left. intros y [<-|Hy]; auto.
      * right. intro H. apply Hxs. intros y Hy. apply H. now right.
    + right. intro H. apply Hx. apply H. now left.
Defined.

Definition dec_some {A} (xs : list A) (P : A -> Prop)
    (test : forall x, Dec (P x)) : Dec (some xs P).
Proof.
  unfold some. induction xs as [|x xs IH].
  - right. intros [y [H _]]. inversion H.
  - destruct (test x) as [Hx|Hx].
    + left. exists x. split; [now left | exact Hx].
    + destruct IH as [Hxs|Hxs].
      * left. destruct Hxs as [y [Hy HP]]. exists y. split; [now right | exact HP].
      * right. intros [y [[<-|Hy] HP]]; [contradiction|].
        apply Hxs. now exists y.
Defined.

Definition optional_eq (x y : option N) : Dec (x = y).
Proof. unfold Dec. decide equality. apply N.eq_dec. Defined.

Definition dec_le (x y : N) : Dec (x <= y).
Proof. destruct (x <=? y) eqn:H; [left; now apply N.leb_le | right; now apply N.leb_nle]. Defined.

Definition dec_unique (xs : list N) : Dec (NoDup xs).
Proof.
  induction xs as [|x xs IH].
  - left. constructor.
  - destruct (in_dec N.eq_dec x xs).
    + right. intro H. inversion H. contradiction.
    + destruct IH.
      * left. now constructor.
      * right. intro H. inversion H. contradiction.
Defined.

Ltac decide_formula :=
  repeat first [ apply dec_and | apply dec_or | apply dec_le | apply dec_not | apply dec_implies
               | apply dec_every; intro | apply dec_some; intro
               | apply optional_eq | apply N.eq_dec
               | apply (in_dec N.eq_dec) | apply dec_unique ].

Definition decide_legal (i : Instance) (rs : list Row) : Dec (legal i rs).
Proof.
  unfold legal, separated, location, coexist, disjoint.
  decide_formula.
Defined.

Definition check (i : Instance) (rs : list Row) : bool :=
  if decide_legal i rs then true else false.

Theorem check_iff_legal : forall i rs, check i rs = true <-> legal i rs.
Proof.
  intros i rs. unfold check. destruct (decide_legal i rs) as [H|H].
  - split; auto.
  - split; [discriminate | contradiction].
Qed.

Theorem reject_iff_illegal : forall i rs, check i rs = false <-> ~ legal i rs.
Proof.
  intros i rs. unfold check. destruct (decide_legal i rs) as [H|H].
  - split; [discriminate | contradiction].
  - split; auto.
Qed.
