# Brief pack templates

The three file shapes the `brief-from-document` skill writes. Fill every slot; a slot with nothing to
say gets `none` or `not given`, never a deleted heading. Everything is business language: no schema,
table or column names anywhere in a pack. Keys, bindings and table names are left to `/backbone-plan`.

## Terms used in the templates

- **Tier** says how deep a use case sits in the dependency chain:
  - `single-fact`: reads one fact (one business process recorded at one grain: orders, invoices,
    production runs, stock snapshots).
  - `shared-grain`: rolls metrics from one or more other use cases onto a common grain (for example
    product × site × month) so a cross-fact KPI can be computed there. Inventory turns (cost of sales
    over average stock), DSO and the cash conversion cycle live at this tier. A use case that reads a
    shared-grain use case is itself `shared-grain`; it reads a ratio's additive parts and recomputes
    the ratio, never the ratio itself.
- **Kind** says how a metric is computed:
  - `sum`, `count`, `distinct count`: an aggregation over the fact.
  - `snapshot`: a balance read at a point in time (stock on hand at month end).
  - `derived`: an expression over other metrics, evaluated **after** they are aggregated, so a ratio
    is recomputed from its summed parts and never averaged row by row.
  - `balance roll-forward`: per period, opening + in − out = closing, each opening being the previous
    period's closing. A bridge (opening, each movement, closing) is **one** metric of this kind with
    its movements listed in Inputs, never separate metrics in separate briefs.
- **Inputs** names, for a `derived` metric, the metrics of this brief it is computed from; for a
  metric that reads another use case, that use case's metric as `<use_case>.<metric>`, with any
  offset or window (`<use_case>.<metric> (prior quarter)`, `<use_case>.<metric> (last 12 months)`,
  `<use_case>.<metric> (all time)`), and for a balance how it is read: closing, opening, average,
  minimum or maximum (`<use_case>.<metric> (closing)`, `(average, last 4 quarters)`).
- **Date rule**, for a metric read from another use case, is that metric's own date rule: each input
  keeps its own.
- **Page is mandatory on every row**: `p. N`, the document's physical page, 1-based.

---

## Use-case brief: `NN-<use_case>-brief.md`

```markdown
# <Use case title>: brief

Pack: <pack>
Use case: <use_case>
JTBDs: <JTBD name>; <JTBD name>
Tier: single-fact | shared-grain
Depends on: 01-foundation-brief.md, <NN-file> | 01-foundation-brief.md
Status: ready to plan | waits for <NN-file>[, <NN-file>…] | waits for system: <data need>[, …] (both waits may appear, separated by `; `; list only this brief's own data needs, not those of the briefs it waits for; the foundation brief is never listed as a wait)
Source pages: p. 4, p. 7–9

## Question
<the business question this use case answers, in the document's own words where it has them>

## Grain (hint)
<one row per …; a hint for /backbone-plan, not a decision>

## Metrics
| Metric | Definition | Kind | Inputs | Date rule | Page |
|---|---|---|---|---|---|
| <name> | <plain-language definition, formula as the document gives it> | <kind> | <inputs or none> | <which date places it in a period> | p. N |

## Dimensions
<each dimension, with what it means>
Does not conform: <dimension> (<why it cannot be shared with the other use cases>) | none

## Period and refresh
<period basis, history depth, refresh latency>

## Control
<what this use case reconciles to, and the tolerance if the operator gave one>

## Scope notes
<inclusions, exclusions, confirmed document rules with page cites, open caveats>

## Owners
<owner and stakeholders, or "not given">
```

An **increment brief** (`NN-<use_case>-increment-brief.md`) has the same header, `Depends on:` naming
the brief it amends, and only the sections that change, each stating the change against the amended
brief.

---

## Foundation brief: `01-foundation-brief.md`

```markdown
# <Pack title>: foundation brief

Pack: <pack>
Use case: foundation
JTBDs: all in scope
Tier: foundation
Depends on: none | <earlier pack>/01-foundation-brief.md
Status: ready to plan
Source pages: <pages that name entities or structure>

## Systems
| Data need | System | Landed | Page |
|---|---|---|---|
| <business data the use cases need> | <system name the operator gave, or "unknown"> | yes / no / unknown | p. N, or `Q2`/`Q3` when the need comes from an answer rather than the document |

## Entities
<each entity in ontology terms (party, product, salesorder …), with the role it plays here>

## Company structure
<legal entities, sites, geographies, currencies, fiscal calendar>

## Prerequisites
<what must exist before the use-case briefs can be planned: systems to land, reference lists to supply>

## Scope notes
<inclusions, exclusions, open caveats>
```

On a tenant that already has a design plan, write `01-foundation-increment-brief.md` instead: the same
shape, holding only the entities, systems and structure the design plan does not already have.

---

## Recommendation: `00-recommendation.md`

```markdown
# <Pack title>: recommendation

Pack: <pack>
Tenant: <TID>
Source document: <file name>, <page count> pages, sha256 <hash>
First run: <date>
Last revision: <date>

## Summary
<what the document asks for, what to build, how many briefs; under 15 lines>

## JTBDs
| JTBD | Priority | Status | Use cases | Document items | Pages |
|---|---|---|---|---|---|
| <job> | 1 | in scope / parked | <use_case>, <use_case> | <each dashboard, report or section serving it, with page> | p. N–M |

## Build order
| NN | Brief file | Use case | Tier | Depends on | Status this run | Plan file |
|---|---|---|---|---|---|---|
| 01 | 01-foundation-brief.md | foundation | foundation | none | unplanned / planned / increment pending | configs/design_plan.md |

## Dependency map
<one mermaid flowchart LR block: one subgraph per use case, one node per in-scope metric;
solid --> for same-fact edges, dotted -.-> (labelled with any offset) for cross-use-case edges>

## KPI register
| KPI | Page | Placed in | Parked | Not buildable |
|---|---|---|---|---|
| <every KPI the document names, exactly once> | p. N (also p. M) | <use_case> or blank | <date> or blank | <trigger> or blank |

## Answers
| Q | Question | Proposed answer | Operator | Outcome |
|---|---|---|---|---|
| Q1 | <question> | <proposal and its evidence> | <reply> | known (<file>) / confirmed / changed / skipped |

## Document rules
| Rule | Page | Proposed as | Operator |
|---|---|---|---|
| <a rule the document states> | p. N | <how it would be applied> | confirmed / changed: <how> |

## Parked
| Item | Kind | Reason | Date | Unparked |
|---|---|---|---|---|

## Not buildable
| Item | Page | Trigger | Reason | Date | Cleared |
|---|---|---|---|---|---|

## Risks and prerequisites
<systems not landed, planner capability a brief waits for, rules left open, plans not matched to a brief>

## Shared with earlier packs
<use cases this pack shares with an earlier pack, by file, or "none">

## Next step
<the exact command for the first unplanned brief in build order, and the use-case name to give the plan>

## Revisions
| Date | Files written | Answers changed | Parked / unparked |
|---|---|---|---|
```

Rows in `## Parked`, `## Not buildable` and `## Revisions` are never deleted.
