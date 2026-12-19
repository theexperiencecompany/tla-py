---- MODULE Counter ----
EXTENDS Naturals

CONSTANT Limit

VARIABLE count

Init == count = 0

Increment == count' = (count + 1) % Limit

Next == Increment

Small == count < 3
====
