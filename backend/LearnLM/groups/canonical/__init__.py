"""
The canonical question substrate (D-core Phase 2). PURE CODE.

Nothing in this package reads or writes the database, calls a provider or
touches a question. It defines what a question MEANS — types, values,
comparators, execution kinds, the problem specification and its constraints
— and generates the per-language code that carries those meanings to and from
a learner's program. Questions are moved onto it in later phases, through the
pipeline, never by this package.

    types        the closed type system, canonical JSON and the wire format
    comparators  typed comparison; never rendered text for typed outputs
    kinds        function, in_place, operations, io_stream
    constraints  per-parameter predicates and the validator self-test
    spec         ProblemSpec: the canonical source of truth of a question
    bindings     starters and harnesses for python, javascript, java, c, cpp
"""
