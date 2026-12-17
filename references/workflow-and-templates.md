# Workflow, Seven-Dimension Checklists & Theoretical Toolkit

> On-demand reference for `system-xray` v2.0. Orchestrator execution steps live in `agent/prompts/system.md`; scoring anchors live in `references/scoring-calibration.md`.

---

## Stage 0: Intake & Scoping (Clarify Once, Only If Ambiguous)

Clarify only what cannot be inferred from the user's prompt:
1. **System boundary**: Entity vs. relational interaction? Exact scope?
2. **Presenting question**: Crisis response, investment/strategic judgment, due diligence, or full structural check-up?
3. **Access level**:
   - **Insider**: Offer targeted questions from `references/question-banks.md` first. Treat insider testimony as high-directness unpublished observation with known vantage point/incentives — cross-check load-bearing claims against observable outcomes.
   - **Outsider**: Go straight to multi-source public investigation.
   - **Mixed**: Run public investigation first, then ask targeted gap questions.

If the system and intent are clear, do **not** stall with boilerplate questions — infer the track and launch immediately.

---

## Stage 1: System Cartography

Before scoring, map four structural layers:
- **Agents**: Decision-makers, operators, external counterparties; stated objectives vs. revealed preferences.
- **Rules**: Formal rules (laws, charters, contracts), informal norms ("how things actually work"), and **meta-rules** (who can change the rules).
- **Resource flows**: Capital, compute/supply, attention, talent, information, legitimacy — where value accumulates, leaks, or bottlenecks.
- **Temporal context**: Lifecycle phase, critical junctures, irreversible path dependencies.

---

## Stage 1.5: Competing Hypotheses (ACH — Heuristic Guard Against Anchoring)

In full mode, generate **2–4 genuinely competing explanations** for why the system behaves as observed, and test key findings against them (`C` Consistent / `I` Inconsistent / `N` Neutral).
- One independent, high-credibility `I` outweighs many shared `C`s.
- **No mechanical guillotine**: `agent/tools/ach_score.py` computes a heuristic weighted ranking and flags single-source eliminations (`i_count == 1`), because an official T1 denial may be strategic framing rather than ground truth.
- Carry surviving hypotheses into the diagnosis; where two hypotheses imply different scores, report an explicit range (e.g. `D6: 2–3/5`).

---

## Stage 2: Seven-Dimensional Diagnostic Protocol

> **Focal-depth rule**: Assign calibrated 1–5 scores and trajectories (`↑`/`→`/`↓`) to **all 7 dimensions** (read `references/scoring-calibration.md` first), then allocate deep multi-paragraph narrative to the **2–3 highest-tension / lowest-health dimensions** driving the system's fate. Keep healthy/uneventful dimensions crisp (1 compact paragraph).

### D1: Boundary Topology — 边界结构
- **Core question**: Where are the hard walls and soft membranes, and how healthy are they?
- **Check**: Hard constraints (legal, physical, capital, technical ceilings); soft constraints (trust capital, norms, Soft Budget Constraint expectations); boundary permeability (ossified vs. dissolving); Williamson transaction-cost discontinuities; regulatory/boundary arbitrage.
- **Pathologies**: *Boundary erosion* · *Fortress syndrome* · *Parasite load*.

### D2: Incentive Architecture — 激励机制
- **Core question**: Do reward signals produce the behavior the system needs to survive?
- **Check**: Stated vs. actual rewards (incentive compatibility); principal-agent chain length; game structure (positive-sum / zero-sum / tragedy of the commons); Goodhart gaming; Schelling focal points; compensation topology.
- **Pathologies**: *Incentive inversion* · *Moral hazard cascade* · *Cobra effect* · *Nash trap*.

### D3: Information Neurology — 信息与反馈
- **Core question**: Can the system's brain perceive reality accurately and act on it?
- **Check**: Signal-to-noise ratio (flattery/CYA filtering); Ashby's Law of Requisite Variety; stabilizing vs. amplifying feedback loops; information asymmetry blind spots; decision latency; recursive self-correction (VSM System 5).
- **Pathologies**: *Fantasy world syndrome* · *Positive feedback death spiral* · *Negative feedback failure* · *Ashby violation* · *Observer collapse*.

### D4: Temporal Metabolism — 演化能力
- **Core question**: Is the system consuming its future to fund its present, or building adaptive reserves?
- **Check**: Net negentropy import (talent, capital, ideas); real-options portfolio; antifragility vs. fragility (Taleb); finite vs. infinite game orientation (Carse); implicit discount rate; succession & renewal mechanisms.
- **Pathologies**: *Temporal cannibalism* · *Evolutionary lock-in* · *Heat death trajectory* · *Renewal theater*.

### D5: Legitimacy & Narrative — 合法性与叙事
- **Core question**: Does the system's story about itself still hold for insiders, outsiders, and reality?
- **Check**: Founding myth coherence; internal alignment across units; external legitimacy (users, regulators, markets, public); narrative-reality gap; meaning vs. pure transaction; mythos renewal capacity.
- **Pathologies**: *Narrative collapse* · *Legitimacy debt* · *Identity crisis* · *Cargo cult performance*.

### D6: Coupling Architecture — 耦合与依赖
- **Core question**: Are internal and external connections too tight, too loose, or in the wrong places?
- **Check**: Internal tight vs. loose coupling; single points of failure (suppliers, founders, platforms, chokepoints); modularity & fault isolation; contagion pathways; financial/operational/goodwill buffers; ecosystem network position.
- **Pathologies**: *Tight coupling catastrophe* (Perrow) · *Dependency trap* · *Cascade architecture* · *Premature decoupling*.

### D7: Power Topology — 权力结构
- **Core question**: Who decides what, how is authority contested, and how does succession work?
- **Check**: Formal authority & veto holders; informal shadow power networks; coalitions/factions & switching costs; succession institutionalization; obstructive veto nodes; power-accountability symmetry.
- **Pathologies**: *Shadow power structure* · *Veto trap* · *Power vacuum* · *Winner-take-all cascade*.

---

## Relational Systems: Seven-Dimension Reinterpretation

When `system_type = relational`, the object is the **interaction structure itself**. Health measures **manageability & stability** (a well-managed rivalry with clear red lines and hotlines scores higher than an uninstitutionalized friendship).

| Dimension | Entity System | Relational System (`relational`) |
|---|---|---|
| **D1 边界结构** | Hard walls & soft membranes | **Red lines & rules of engagement**: explicit, understood, respected, or being probed away? |
| **D2 激励机制** | Stated vs. rewarded behavior | **Payoffs to restraint vs. escalation**: first-mover advantage? domestic rewards for brinkmanship? |
| **D3 信息与反馈** | Internal signal fidelity | **Signaling fidelity & miscalculation risk**: crisis hotlines/backchannels active, or signaling through strikes? |
| **D4 演化能力** | Seed corn vs. renewal | **Escalation ratchet & off-ramps**: does every round raise the baseline of "normal" friction? |
| **D5 合法性与叙事** | Founding story vs. reality | **Coexistence narrative**: do actors still recognize each other's right to exist, or is compromise domestic suicide? |
| **D6 耦合与依赖** | Buffers & SPOFs | **Entanglement & contagion**: do proxies, alliance pledges, or supply chokepoints turn local sparks into systemic fires? |
| **D7 权力结构** | Internal authority & succession | **Polarity & escalation vetoes**: symmetric deterrence vs. power transition (Thucydides zone); who can veto escalation? |

**Relational pathologies**: *Escalation ratchet* (D4) · *Signal inversion* (D3) · *Rigid entanglement* (D6) · *First-mover incentive* (D2) · *Coexistence narrative collapse* (D5).

---

## Stage 3: Cross-Dimensional Interactions, Danger Zones & Analogies

1. **Danger/Survival Signatures**: Run `--danger-zones` on the 7 scores. Treat hits as **structural warning priors** to verify against mechanism evidence, not deterministic fate.
2. **Core Interaction Loops**: Identify only the genuine causal transmissions (`Strong`/`Weak` — skip empty pair boilerplate). Optional: run `--causal` to verify loop closures, structural centrality, and prescription spillover conflicts. Remember: graph centrality is a heuristic screen, not Meadows' leverage hierarchy itself.
3. **Known Cross-Dimensional Patterns** (naming aid, not a rigid box):
   - *Trust death spiral* (D1×D2×D5) · *Innovation theater trap* (D4×D5×D2)
   - *Information-incentive doom loop* (D3×D2) · *Legitimacy-coupling cascade* (D5×D6)
   - *Temporal-boundary squeeze* (D4×D1) · *Power-information doom loop* (D7×D3)
   - *Succession-temporal squeeze* (D7×D4) · *Power-legitimacy spiral* (D7×D5)
4. **Historical Analogies**: Run `find_analogies(scores, system_type, top_k=3)` (magnitude-aware Euclidean similarity across 55 cases). Always name **key structural divergences** between the current system and the matched case.

---

## Stage 4–5: Risk Nodes, Evolution Scenarios, Prescriptions & Predictions

- **Risk Nodes (1–3)**: Precise naming, concrete failure cascade, realistic time horizon, observable trigger.
- **Evolution Scenarios (2–4)**: Derive scenarios directly from the system's actual dynamics and surviving ACH hypotheses — **do not force fixed thermodynamic labels** if they don't fit. Include rough probability ranges only when evidence supports them.
- **Prescriptions (3–5)**: Monday-morning concrete actions naming target mechanism, second-order spillovers, and who will resist. Always respect what is currently keeping the system from failing before proposing disruption. (When evaluating constraint release, redundancy/defect removal, or anomalous persistence, load `references/asymmetry-lens.md` on demand for Chesterton's-fence checks, bottleneck shifts, and reversible micro-probes.)
- **Falsifiable Predictions (3–5)**:
  - Required fields: `prediction`, `falsification_condition`, `time_horizon` (`YYYY-MM-DD`), `event_type` (`occurrence` | `persistence`), `confidence` (`0.0–1.0`), `dimension_link` (`D1–D7`), `source_step`.
  - **Natural calibration**: Report your genuine probability distribution — **never force artificial `≥0.8` or `≤0.3` quotas**.
  - **Symmetric temporal adjudication**:
    - `persistence` ("X continues until D"): falsifiable early; confirmable only when `as_of >= D`.
    - `occurrence` ("X happens by D"): confirmable early; falsifiable only when `as_of >= D`.

---

## Theoretical Toolkit (Use Where Illuminating, Never as Decoration)

| Theory | Core Insight | Best Applied To |
|---|---|---|
| Coase / Williamson | Organizations exist where market transaction costs dominate | Boundary decisions, vertical integration |
| Ostrom | Polycentric governance of shared resources | Commons, open ecosystems, consortia |
| Beer (VSM) | Five recursive subsystems balance autonomy & control | Corporate & bureaucratic cybernetics |
| Prigogine | Open systems resist entropy by importing negentropy | Innovation, renewal, crisis metabolism |
| Carse | Finite games optimize winning now; infinite games keep playing | Leadership horizon & strategy |
| Taleb | Antifragility gains from bounded disorder | Buffers, fragility, stress testing |
| Hirschman | Exit, Voice, and Loyalty govern response to decline | Talent, users, coalition stability |
| Perrow | Tight coupling + interactive complexity = normal accidents | Supply chains, financial/tech cascades |
| Meadows | Parameters < Buffers < Info Flows < Rules < Goals < Paradigms | True high-leverage interventions |
| Schelling / Jervis | Focal points, commitment, deterrence & perception spirals | Relational conflicts & geopolitics |
| Heuer (ACH) | Disconfirming evidence beats confirming evidence | Competing-explanation triage |
