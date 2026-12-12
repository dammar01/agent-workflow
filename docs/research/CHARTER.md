# Research Charter — Coding-Agent Effectiveness & Resource Allocation

Adopted by the maintainer on 2026-10-05 as the research boundary of `agent-workflow`. It sets
the direction; [`CONTRACT.md`](CONTRACT.md) still governs how evidence is recorded.

Amended by the maintainer on 2026-12-12 in
[DEC-088](decisions/DEC-088-charter-objective-five-targets-with-resource-allocation-lens.yaml):
§1 now states the objective as five measured targets in a fixed priority order, and the
resource-allocation framing of the original charter is kept as the lens through which the cost
and autonomy targets are studied. The remaining sections are unchanged except where noted.

## Development and Research Relationship

Clarified by the maintainer on 2026-11-11 in
[DEC-087](decisions/DEC-087-engineering-readiness-keeps-technical-staging-separate-from-research-validation.yaml).

Exoma should evolve continuously based on practical needs, engineering discoveries, and
opportunities for improvement. Its development must not be constrained by the research
agenda or require formal research validation before new ideas can be implemented.

Relevant findings from research papers, emerging concepts, or engineering observations
may follow either of two paths:

1. **Direct Implementation:** When a finding has clear relevance and sufficient technical
   feasibility, it may be explored, prototyped, or implemented directly in Exoma. Its
   effectiveness and limitations can be evaluated afterward through usage, testing, and
   further experimentation.
2. **Research and Evaluation:** When the underlying concept, applicability, expected
   benefits, or potential risks are still unclear, it may first be investigated through
   agent-workflow. This can involve theoretical analysis, hypothesis formulation,
   experiments, and comparative evaluation before deciding whether and how it should be
   adopted.

These paths are not mutually exclusive or strictly sequential. Implementation may
generate new research questions, while research may inspire new implementations. Findings
from both environments should continuously inform each other.

**The purpose of agent-workflow is not to control what Exoma is allowed to implement,
but to help understand, evaluate, and learn from what Exoma implements.**

The research-scope rules below determine inclusion in this repository's research program.
They do not veto Exoma product development. An engineering decision still needs a problem,
technical rationale, relevant authorization and technical acceptance; claims of
effectiveness require evidence appropriate to the claim.

The charter numbers its own questions `CQ1`–`CQ6` and its hypothesis `CH1`. They are not record
IDs: a research question record is `RQ-NN` and a hypothesis record `H-NNN`
([questions.md](questions.md), CONTRACT.md §16). `CQ1` is RQ-16, not RQ-01. Where the charter's
items are tracked:

| Charter | Record | Note |
| --- | --- | --- |
| CQ1 Optimal agent decomposition | RQ-16 | new |
| CQ2 Agent scaling | RQ-17 | new |
| CQ3 Token efficiency | RQ-01 | carried by an existing question |
| CQ4 Coordination efficiency | RQ-02 (human coordination), RQ-13 (runtime coordination) | split across two |
| CQ5 Context allocation | RQ-01 | carried by an existing question |
| CQ6 Human intervention | RQ-02 | carried by an existing question |
| CH1 Diminishing marginal return | H-016 | draft until an experiment tests it |
| T1 Correctness and evidence integrity | RQ-11 (independent verifier), RQ-01 | §1, added by DEC-088 |
| T2 Effectiveness | RQ-06 (persistent knowledge), RQ-08 (adaptive harness) | §1, added by DEC-088 |
| T3 Reduced human direction | RQ-02 | §1, added by DEC-088; same record as CQ6 |
| T4 Epistemic reliability | RQ-07a, RQ-11 | §1, added by DEC-088 |
| T5 Speed and cost effectiveness | RQ-16, RQ-17, RQ-01 | §1, added by DEC-088; studied through CQ1–CQ5 |

Cite the record ID when writing about evidence; use the `CQ`/`CH` label only to point back to
this text.

## 1. Research Objective

(Amended 2026-12-12 in DEC-088.)

`agent-workflow` studies whether the mechanisms of Exoma make coding agents more effective
problem-solvers, under which conditions, at what cost, and with which limits. The objective
it serves is Exoma's:

> **To make coding agents more effective problem-solvers by reducing human supervision,
> unnecessary effort, execution errors, and epistemic uncertainty, while grounding decisions in
> verifiable repository evidence and maintaining a proportional cost-to-result ratio.**

Five targets make the objective measurable. Each is measured and reported on its own (§2,
measurement level); none is folded into a composite score that hides a trade-off.

| Target | What improves | Measured as (at least) |
| --- | --- | --- |
| T1 Correctness and evidence integrity | results meet acceptance criteria and constraints; claims rest on evidence | verified completion against criteria fixed before the run; unsupported-claim rate; regressions |
| T2 Effectiveness | problems are solved, not only changed | verified completion rate; recovery after failure |
| T3 Reduced human direction | the user stops supplying context that exists, repeating instructions, or correcting avoidable misunderstanding | human interventions per task, by kind |
| T4 Epistemic reliability | verified facts, falsified claims, hypotheses, assumptions, unknowns and inconclusive findings stay distinct | claim classification (CONTRACT.md §16, schema v4) against evidence |
| T5 Speed and cost effectiveness | time and cost are proportional to a correct, verified result | time to verified completion; tokens and cost per verified success |

The targets are ordered. A result is read in this order and never concluded from one
dimension alone:

1. correctness and evidence integrity (T1, T4) are requirements, not trade-offs;
2. effectiveness and reduced human direction (T2, T3) come next;
3. speed and cost (T5) are optimized only without harming the first two.

Autonomy here means **governed autonomy**: fewer avoidable interventions inside the limits the
user and the runtime set, not unrestricted autonomy (§5, §7). The fewest tokens is not a
target; a proportional cost for a verified result is.

### Research lens: resource allocation

The original objective of this charter remains the lens for T3 and T5. `agent-workflow`
studies **how much agentic computation should be allocated to a task**, rather than to
maximize the number, breadth, or autonomy of agents.

The central problem is:

> **Given a task and a bounded resource budget, how should work be decomposed across agents so that additional agentic computation produces sufficient marginal task value?**

The project therefore treats agent delegation as a **resource allocation problem**, not merely as a multi-agent architecture problem.

---

## 2. Primary Research Question

### CQ1 — Optimal Agent Decomposition

> **What degree of agent decomposition is optimal for a task under constraints of token usage, latency, human intervention, and coordination overhead?**

The objective is not to prove that more agents are better or worse.

The objective is to determine:

> **when additional agentic computation is still worth its cost, and when additional decomposition becomes inefficient.**

Formally:

$$
R^* =
\arg\min_R Cost(R)
\quad
\text{subject to}
\quad
Quality(R) \ge Q_{target}
$$

where:

$$
R = (N, T, L, H, K)
$$

and:

* \(N\) = number of delegated agent executions
* \(T\) = token/computation cost
* \(L\) = latency
* \(H\) = human intervention
* \(K\) = coordination overhead

### Two levels: measurement and decision

(Added 2026-10-05: the components above have no common unit — quality is a rate, tokens a
count in thousands, latency seconds, intervention a count, coordination partly an estimate —
so no formula in this charter adds them as they are measured.)

**Measurement level.** Each quantity is measured and reported on its own, per task and per
decomposition level:

$$
Q,\quad T,\quad L,\quad H,\quad K
$$

and their differences between levels, \(\Delta Q, \Delta T, \Delta L, \Delta H, \Delta K\).
A finding at this level names the quantity it is about; it never states a total cost.

**Decision level.** Only an experiment that states its normalization (\(\hat T, \hat L, \hat H,
\hat K\), each mapped to a common scale) and its weights (\(w_T, w_L, w_H, w_K\), set by that
experiment or its context, and reported with the result) forms a cost:

$$
Cost(N)
=
w_T \hat T(N) + w_L \hat L(N) + w_H \hat H(N) + w_K \hat K(N)
$$

and the decision it supports:

$$
N^*
=
\arg\min_N Cost(N)
\quad
\text{subject to}
\quad
Q(N) \ge Q_{target}
$$

\(Cost(R)\) above, \(\Delta Cost_i\) in §3 and \(C(N)\) in §10 mean this decision-level cost,
under a stated normalization and weights. Different weights can give a different \(N^*\) from
the same measurements; a result is therefore reported with its weights, and the raw
measurements are kept so it can be recomputed.

---

## 3. Core Hypothesis

### CH1 — Diminishing Marginal Return

> **Increasing agentic decomposition does not produce linear improvement in task outcome. Beyond a task-dependent point, additional agents produce diminishing or negative marginal returns because coordination, token, latency, and intervention costs increase.**

Expected relationship:

$$
\Delta Quality_i
=
Quality(R+i)-Quality(R)
$$

while:

$$
\Delta Cost_i
=
\Delta T_i+
\Delta L_i+
\Delta H_i+
\Delta K_i
$$

An additional agent is justified only when:

$$
\boxed{
\Delta Quality_i > \Delta Cost_i
}
$$

The practical meaning of the inequality depends on the chosen normalization of each cost component. The equation is therefore a research objective, not a claim that these quantities are already directly comparable.

---

## 4. Secondary Research Questions

### CQ2 — Agent Scaling

> **How does task outcome change as the number of delegated agent executions increases?**

Study:

$$
N \rightarrow Quality
$$

The experiment should identify whether the relationship is:

* increasing,
* saturating,
* or degrading after a certain point.

The goal is to identify a task-dependent **useful decomposition range**, not a universal optimal number of agents.

---

### CQ3 — Token Efficiency

> **How much additional task value is obtained per unit of additional token/computation expenditure?**

Measure:

$$
Efficiency_T
=
\frac{\Delta Quality}{\Delta Tokens}
$$

The relevant question is not whether delegation saves tokens in absolute terms.

The relevant question is:

> **whether the additional tokens spent on delegated computation produce enough additional task value.**

---

### CQ4 — Coordination Efficiency

> **How does coordination overhead change as agent decomposition increases, and at what point does coordination offset the benefit of additional agents?**

Coordination includes, where observable:

* task decomposition,
* context preparation,
* handoff,
* result interpretation,
* continuation,
* verification,
* synthesis.

This separates:

$$
Agent\ Computation
$$

from:

$$
Coordination\ Computation
$$

because increasing the number of agents may increase both simultaneously.

---

### CQ5 — Context Allocation

> **Does externalizing repository exploration and analysis to secondary agents improve the allocation of primary-agent context, rather than merely reducing token usage?**

The project must distinguish:

$$
Context\ Saved
$$

from:

$$
Useful\ Context\ Allocation
$$

A reduction in primary-agent context is not automatically a positive outcome if relevant information is lost or additional coordination is required.

---

### CQ6 — Human Intervention

> **How does agent decomposition affect the amount of human intervention required to reach a successful task outcome?**

Measure:

$$
Efficiency_H
=
\frac{\Delta Quality}{\Delta HumanIntervention}
$$

The desired system is not necessarily the one with zero human intervention.

The research asks whether additional agents:

* reduce intervention,
* merely move intervention to another stage,
* or create additional intervention through coordination and correction.

---

## 5. Central Research Model

The project investigates the following relationship:

$$
\boxed{
(N,\ Allocation,\ Context)
\rightarrow
(Quality,\ Tokens,\ Latency,\ Human,\ Coordination)
}
$$

The core optimization target is:

$$
\boxed{
\text{maximize task value subject to resource constraints}
}
$$

not:

$$
\text{maximize agent count}
$$

and not:

$$
\text{maximize unrestricted autonomy}
$$

(Amended 2026-12-12 in DEC-088.) Reducing avoidable human direction (§1, T3) is a target;
removing the user's authority over scope, approval and acceptance is not.

---

## 6. Specialist and Generalist Boundary

`agent-workflow` does **not** aim to build a general-purpose multi-agent system merely because such systems have broader capability.

Specialized agents may be used as experimental components, but specialization is not itself the research objective.

The project specifically studies:

> **whether and when composing additional agentic components produces sufficient marginal value to justify its resource and coordination cost.**

For inclusion as research infrastructure here:

* adding more specialized agents is valid only when it enables a measurable experiment;
* implementing broader agent capabilities is not sufficient justification;
* feature parity with another general agent harness is not a project objective.

A system having a broader abstraction or more features does **not** invalidate this research.

---

## 7. Explicit Non-Goals

The following are **not** primary goals of the project:

1. Building the most general agent harness.
2. Maximizing the number of available specialized agents.
3. Reproducing another agent platform's feature set.
4. Proving that multi-agent systems are universally superior to single-agent systems.
5. Eliminating human involvement entirely. (DEC-088: T3 reduces avoidable direction; the
   user keeps scope, approval and acceptance.)
6. Maximizing raw benchmark score without considering resource expenditure.
7. Adding infrastructure solely because another agent framework already has it.
8. Adding an Exoma capability because a paper describes it. (Added 2026-12-12 in DEC-088: a
   paper is a source of hypotheses here, not a specification.)

A new research subsystem here must therefore be justified by its relationship to the
research questions. This restriction does not govern Exoma's product-feature choices.

---

## 8. Research Decision Rule for New Features

Before adding a subsystem to this research program, answer:

### Problem

What research problem does this feature enable us to investigate?

### Variable

Which measurable research variable does it change?

Examples:

* number of agents,
* token allocation,
* context allocation,
* coordination overhead,
* latency,
* human intervention.

### Experiment

What comparison becomes possible because of this feature?

### Evidence

What observable data will determine whether the feature contributes useful knowledge?

### Complexity

What implementation and operational complexity does the feature introduce?

### Existing Mechanism

Can the current architecture already support the experiment without adding the feature?

A feature that cannot answer these questions should be considered **out of research scope**, even when it improves product capability.
It may still be implemented in Exoma on engineering grounds; a later observation may
motivate a new research question.

---

## 9. Required Evidence Discipline

Research conclusions must distinguish:

### Implemented

The mechanism exists in code.

### Observed

The mechanism has been exercised in real usage or controlled execution.

### Validated

A controlled experiment provides sufficient evidence for the stated claim.
This describes validation of a research claim. A `DEC` may instead meet the bounded
direct-use criteria in CONTRACT.md §14; that decision status does not establish causal
effectiveness or generalisation. Implemented, technical-test results and scientific
validation remain distinct.

These states must never be conflated.

(Added 2026-12-12 in DEC-088.) Within a record, each claim also carries an epistemic class —
Verified, Supported, Contradicted, Hypothesis, Assumption, Unknown or Inconclusive — and the
evidence tier it rests on ([methodology.md](methodology.md)). The class describes one claim;
`validation_status` still describes the record and is set only by the maintainer
(CONTRACT.md §14, §16).

In particular:

> **A higher success rate after adding agents is not sufficient evidence that the added agents caused the improvement.**

Possible confounders include:

* task difficulty,
* model variance,
* prompt differences,
* context differences,
* human intervention,
* selection bias,
* task type,
* provider behavior,
* execution retries.

(Added 2026-10-05.) The real-use table of outcomes by delegated calls per task (CASE-012:
tasks with 3–5 calls solved more often than tasks with 6 or more) is a correlation in which
task size and the number of calls move together. It must not be read as an optimal number of
agents or as a useful decomposition range; only an experiment that fixes the task and varies
\(N\) can speak to that (RQ-17).

---

## 10. Primary Experimental Direction

The minimum controlled experiment should compare different decomposition levels while keeping other conditions as constant as practical.

Example:

$$
N = 0,1,2,3,\ldots
$$

For each \(N\), measure:

$$
Quality(N)
$$

$$
Tokens(N)
$$

$$
Latency(N)
$$

$$
Human(N)
$$

$$
Coordination(N)
$$

The primary object of analysis is the **marginal return curve**:

$$
\Delta Q(N)
=
Q(N)-Q(N-1)
$$

against:

$$
\Delta C(N)
=
C(N)-C(N-1)
$$

The important transition is:

$$
\boxed{
\Delta Q(N) \leq \Delta C(N)
}
$$

which indicates that additional decomposition may no longer be justified under the selected cost model.

(Added 2026-10-05.) Here \(\Delta Q(N)\) and \(\Delta C(N)\) are compared only at the decision
level of §2: \(C(N)\) is the normalized, weighted cost, never a raw sum of tokens, seconds and
counts. Each of \(\Delta T, \Delta L, \Delta H, \Delta K\) is still reported on its own.

This threshold is expected to be **task-dependent**, not universal.

---

## 11. Expected Research Contribution

The intended contribution of `agent-workflow` is not a new general agent architecture.

The intended contribution is a framework and empirical analysis for answering:

> **How much agentic computation should be spent on a task, and how should that computation be allocated, before additional decomposition becomes inefficient?**

The project aims to establish that agentic system design should consider:

$$
Capability
+
Resource\ Cost
+
Coordination\ Cost
$$

rather than evaluating agent architectures only by final task quality.

---

## 12. Instructions for Code Agents

When modifying `agent-workflow`, treat this document as the research boundary.

### Prefer changes that:

* create or improve measurable experimental variables;
* improve telemetry needed to answer an RQ;
* improve controlled comparison;
* reduce measurement ambiguity;
* improve reproducibility;
* improve evidence provenance;
* test a stated hypothesis.

### Be skeptical of changes that:

* only add general-purpose capabilities;
* only increase the number of agents;
* only imitate features from another agent harness;
* add memory, DAG, specialization, or autonomy without a measurable research purpose;
* increase architectural complexity without improving experimental validity.

### Before proposing major research infrastructure or claiming an addition is research-driven, explicitly state:

```text
Research Question:
Hypothesis:
Variable Changed:
Experiment Enabled:
Expected Measurement:
Why Existing Mechanisms Are Insufficient:
Complexity Introduced:
```

If these cannot be answered, the change should not be treated as research-driven development.

---

## 13. Current Research Position

The project currently treats the following as the working thesis:

> **Agent decomposition is not inherently beneficial. Its value depends on the marginal task improvement obtained relative to the additional token, latency, human, and coordination costs introduced by the decomposition.**

This thesis remains **a hypothesis until controlled experiments validate it**.

(Added 2026-12-12 in DEC-088.) The research program is now evidence-driven before it is
feature-driven: the measurable value of the mechanisms Exoma already has (historical
knowledge, governance and verification, recovery, decomposition) is established before new
ones are proposed here. Experiments EXP-035 to EXP-039 found no premium-load saving for Exoma
in the tested conditions (H-032 to H-035 rejected, H-036 inconclusive); this is recorded as a
result, not removed as an inconvenient one.

The project's goal is therefore not to prove that fewer agents are better.

The goal is to discover:

$$
\boxed{
\text{the task-dependent point at which additional agentic computation stops being worth its cost}
}
$$
