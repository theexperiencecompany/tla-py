---- MODULE Stop ----
EXTENDS Naturals

VARIABLE count

Init == count = 0

Next == count < 2 /\ count' = count + 1

Spec == Init /\ [][Next]_count /\ WF_count(Next)

ReachesFive == <>(count = 5)
====
