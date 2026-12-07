# Design patterns and practices

A menu for design choices. Cite an entry by its heading name, verbatim. Each entry is a summary in our own words; follow the link for the source.

Allowed source domains: domainlanguage.com, refactoring.guru, martinfowler.com, refactoring.com, destroyallsoftware.com, web.stanford.edu. A new source also needs its domain in `PATTERN_SOURCE_DOMAINS` in `scripts/test_workflow.py`.

## Strategy

- Fits: Several interchangeable ways to do one job, chosen at run time or by configuration.
- Costs: One class per variant plus an interface. Overkill for two variants that never change.
- Signs: An if/elif chain on a mode flag that grows when a variant is added.
- Source: [Strategy](https://refactoring.guru/design-patterns/strategy)

## Adapter

- Fits: Code you own must use a third-party or legacy interface that does not match what it expects.
- Costs: One more layer to read and keep in step with the wrapped interface.
- Signs: Callers translate the same foreign shape in several places.
- Source: [Adapter](https://refactoring.guru/design-patterns/adapter)

## Facade

- Fits: Callers need a small entry point to a subsystem with many parts.
- Costs: Can grow into a catch-all that hides too much.
- Signs: Callers import and sequence many internals of one subsystem.
- Source: [Facade](https://refactoring.guru/design-patterns/facade)

## Template Method

- Fits: Variants share a fixed sequence of steps and differ in a few of them.
- Costs: Couples variants to the base class through inheritance.
- Signs: Copied functions that differ in two or three lines.
- Source: [Template Method](https://refactoring.guru/design-patterns/template-method)

## State

- Fits: An object changes behaviour with its state and the state changes follow rules.
- Costs: One class per state; too heavy for two states.
- Signs: Many methods that branch on the same status field.
- Source: [State](https://refactoring.guru/design-patterns/state)

## Command

- Fits: A request must be queued, logged, retried or undone as a value.
- Costs: Adds a class per operation.
- Signs: Callers build the same call with its arguments in several places and need to defer or record it.
- Source: [Command](https://refactoring.guru/design-patterns/command)

## Factory Method

- Fits: Code must create an object whose concrete type depends on context, without naming the type.
- Costs: Adds a creator hierarchy; a plain function is often enough.
- Signs: Construction logic with type checks repeated at call sites.
- Source: [Factory Method](https://refactoring.guru/design-patterns/factory-method)

## Decorator

- Fits: Add behaviour to an object at run time without changing its class or its callers.
- Costs: Many small wrappers make stack traces and ordering hard to follow.
- Signs: Subclass combinations for each mix of optional features.
- Source: [Decorator](https://refactoring.guru/design-patterns/decorator)

## Observer

- Fits: Several parties must react when one object changes, without it knowing them.
- Costs: Hidden control flow and ordering; hard to debug.
- Signs: The source calls each dependent by name and gains a new call for each dependent.
- Source: [Observer](https://refactoring.guru/design-patterns/observer)

## Repository

- Fits: Domain code needs to load and save aggregates without knowing the storage.
- Costs: An extra layer; a thin wrapper over an ORM adds little.
- Signs: Query code and storage detail leak into domain logic.
- Source: [Repository](https://martinfowler.com/eaaCatalog/repository.html)

## Service Layer

- Fits: Several entry points (API, CLI, jobs) need the same application operations with one transaction boundary.
- Costs: A pass-through layer if the operations hold no coordination.
- Signs: The same orchestration copied in each handler or command.
- Source: [Service Layer](https://martinfowler.com/eaaCatalog/serviceLayer.html)

## Gateway

- Fits: One class must wrap access to an external system or resource.
- Costs: One more class per external system.
- Signs: SDK or HTTP calls scattered through business code.
- Source: [Gateway](https://martinfowler.com/eaaCatalog/gateway.html)

## Data Mapper

- Fits: Domain objects and database rows must change independently.
- Costs: Mapping code to write and test.
- Signs: Domain classes shaped by table columns, or schema changes that ripple through domain code.
- Source: [Data Mapper](https://martinfowler.com/eaaCatalog/dataMapper.html)

## Value Object

- Fits: A concept is defined by its values, not by identity: money, a date range, an address.
- Costs: Needs a class and conversions at the edges.
- Signs: The same group of fields passed together, or equal values compared field by field.
- Source: [Value Object](https://domainlanguage.com/wp-content/uploads/2016/05/DDD_Reference_2015-03.pdf)

## Entity

- Fits: A concept has an identity that persists while its attributes change.
- Costs: Identity and lifecycle rules to maintain.
- Signs: Objects compared by id, with history that matters.
- Source: [Entity](https://domainlanguage.com/wp-content/uploads/2016/05/DDD_Reference_2015-03.pdf)

## Aggregate

- Fits: A group of objects must change together under invariants, with one root as the only entry.
- Costs: Large aggregates cause contention; small ones cannot hold the invariant.
- Signs: An invariant spanning several objects that callers can break by updating parts directly.
- Source: [Aggregate](https://domainlanguage.com/wp-content/uploads/2016/05/DDD_Reference_2015-03.pdf)

## Domain Service

- Fits: A domain operation belongs to no single entity or value object.
- Costs: Can become a bucket of procedural code.
- Signs: A function that takes several domain objects and fits none of them.
- Source: [Domain Service](https://domainlanguage.com/wp-content/uploads/2016/05/DDD_Reference_2015-03.pdf)

## Anti-Corruption Layer

- Fits: Another system's model must not shape ours.
- Costs: A translation layer to build and maintain.
- Signs: Foreign names, statuses or shapes spread through domain code.
- Source: [Anti-Corruption Layer](https://domainlanguage.com/wp-content/uploads/2016/05/DDD_Reference_2015-03.pdf)

## Functional Core Imperative Shell

- Fits: Logic must be testable without I/O.
- Costs: Needs data passed in and results passed out instead of direct calls.
- Signs: Logic that can only be tested with mocks of the database, clock or network.
- Source: [Functional Core Imperative Shell](https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell)

## Deep Module

- Fits: A module should offer a simple interface that hides a lot of work.
- Costs: The interface must be designed with care; the body is larger.
- Signs: Many small classes or functions whose interfaces are almost as complex as their bodies.
- Source: [Deep Module](https://web.stanford.edu/~ouster/cgi-bin/book.php)

## Information Hiding

- Fits: A design decision is likely to change and should live in one module.
- Costs: Hiding costs indirection when the decision never changes.
- Signs: One change forces edits in several modules that share a detail.
- Source: [Information Hiding](https://web.stanford.edu/~ouster/cgi-bin/book.php)

## Define Errors Out of Existence

- Fits: An error case can be removed by changing what the operation means.
- Costs: Only applies where the new meaning is acceptable to callers.
- Signs: Many callers carry the same error handling for an edge case.
- Source: [Define Errors Out of Existence](https://web.stanford.edu/~ouster/cgi-bin/book.php)

## Replace Conditional with Polymorphism

- Fits: Behaviour varies by type and the same branch appears in more than one place.
- Costs: One class per type; poor value for a single short branch.
- Signs: A match or isinstance chain on type in a shared function.
- Source: [Replace Conditional with Polymorphism](https://refactoring.guru/replace-conditional-with-polymorphism)

## Speculative Generality

- Fits: Warns against hooks, options or layers added for needs that do not exist yet.
- Costs: Removing them takes a refactor; keeping them costs reading time.
- Signs: An abstract class with one subclass, or a parameter no caller sets.
- Source: [Speculative Generality](https://refactoring.guru/smells/speculative-generality)

## Shotgun Surgery

- Fits: Warns that one change requires small edits in many places.
- Costs: Fixing it means moving behaviour together, which touches all of those places once.
- Signs: A single rule or constant that appears in many files.
- Source: [Shotgun Surgery](https://refactoring.guru/smells/shotgun-surgery)

## Feature Envy

- Fits: Warns that a method uses another object's data more than its own.
- Costs: Moving it can split the old owner's cohesion.
- Signs: A function that calls several getters on one other object.
- Source: [Feature Envy](https://refactoring.guru/smells/feature-envy)

## Primitive Obsession

- Fits: Warns against strings and numbers standing in for domain concepts.
- Costs: A small class per concept.
- Signs: Validation or formatting of the same string repeated; groups of primitives that travel together.
- Source: [Primitive Obsession](https://refactoring.guru/smells/primitive-obsession)
