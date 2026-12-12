# Shared Expense Exact Zero-Sum Balances & Minimum-Transfer Settlement Algorithm

**Status:** Research Specification (Issue `#12`)  
**Downstream Implementation Issues:** `#30` (Shared Expenses: Offline Splitwise-style groups, unequal splits & exact zero-sum balances), `#31` (Shared Expenses: Exact small-group / bounded large-group settlement suggestions & settle-up)  
**Scope:** Mathematical model, split allocation semantics, NP-hardness proof, two-tier solver specification, complexity bounds, optimality metadata, and verifiable test vectors. No Flutter/Dart implementation code or live FX APIs.

---

## 1. Architectural Separation: Two Independent Layers

Erwin's shared expense engine strictly separates **accounting correctness** from **transfer-count optimization**:

| Layer | Responsibility | Mathematical Guarantee | Downstream Owner |
| --- | --- | --- | --- |
| **Layer 1: Exact Zero-Sum Balance Engine** | Records shared expenses (single- or multi-payer, 4 split modes) and recorded settlements; computes per-currency net balances in integer minor units. | **Unconditional exactness:** $\sum_{i \in P} b_i^{(c)} = 0$ for every currency $c$ after every ledger event. Zero floating-point drift. | `#30` |
| **Layer 2: Minimum-Transfer Settlement Solver** | Consumes a single currency's zero-sum net balance vector $b^{(c)}$ and emits a settlement transfer plan $T$ that zeroes every balance while minimizing $|T|$. | **Honest two-tier optimality:** Provably minimum $|T|$ when remaining active participants $N_{\text{rem}} \le N_{\text{exact}}$ (`exact_optimal`), and bounded deterministic heuristic when $N_{\text{rem}} > N_{\text{exact}}$ (`bounded_heuristic`). Zero residual balance is guaranteed in **both** tiers. | `#31` |

**Why this separation matters:**
- Layer 1 is purely linear integer accounting: it is $O(|E| + |P|)$, exact, deterministic, and independent of how users choose to settle up.
- Layer 2 solves an **NP-hard** combinatorial optimization problem. Separating it prevents heuristic transfer choices from ever corrupting balances and allows the UI to disclose solver optimality honestly without questioning balance accuracy.

---

## 2. Layer 1 — Exact Zero-Sum Balance Engine

### 2.1 Integer Minor-Unit Representation & Multi-Currency Isolation

- **Money unit:** Every monetary amount and net balance is represented as a signed 64-bit integer (`int64` on Android, iOS, macOS, Linux, Windows; note that if web/JS is targeted, exact integer range is $\pm (2^{53} - 1)$) denominated in the currency's ISO 4217 minor unit (e.g., `RSD` para with exponent 2, `EUR` cent with exponent 2, `USD` cent with exponent 2, `JPY` yen with exponent 0, `KWD` fils with exponent 3).
- **Floating-point prohibition:** `double` / IEEE-754 floating-point arithmetic MUST NOT be used for split allocation, balance accumulation, or settlement calculation.
- **Per-currency balance vectors (NO silent FX conversion):**
  - A group with participant set $P$ maintains an independent balance vector per currency:
    $$B : \text{CurrencyCode} \to \left(P \to \mathbb{Z}\right), \qquad b^{(c)} = B[c]$$
  - Silent FX conversion across currencies is strictly forbidden: exchange rates vary over time and by payment rail, so converting `RSD` into `EUR` silently would break auditability, surprise users, and violate exact conservation across historical expenses.
  - Each currency $c$ is accounted and settled independently.
- **Sign convention:**
  - $b_i^{(c)} > 0$: participant $i$ is a **creditor** (owed $b_i^{(c)}$ minor units by the group in currency $c$).
  - $b_i^{(c)} < 0$: participant $i$ is a **debtor** (owes $|b_i^{(c)}|$ minor units to the group in currency $c$).
  - $b_i^{(c)} = 0$: participant $i$ is **settled** in currency $c$.

### 2.2 Deterministic Split Allocation (All 4 Modes)

Given an expense with total amount $A \in \mathbb{Z}_{>0}$ in currency $c$, a participating subset $S \subseteq P$ ($k = |S| \ge 1$), and canonical participant ordering by `ParticipantId` ascending (lexicographic UTF-8 code-unit order):

#### Unified Overflow-Safe Largest-Remainder Allocator (Hamilton's Method)

For any non-negative integer weight vector $\{w_i\}_{i \in S}$ with $W = \sum_{i \in S} w_i > 0$, we compute exact integer shares $\{o_i\}_{i \in S}$ summing to $A$ without floating-point arithmetic and without 64-bit multiplication overflow:

```text
function allocateLargestRemainder(total A, weights w[i] for i in S):
  assert A > 0
  W = sum(w[i] for i in S)
  assert W > 0

  // Overflow-safe quotient-remainder decomposition of A / W:
  // A = Q * W + R, with 0 <= R < W
  Q = A div W
  R = A mod W

  for each i in S:
    // Exact value of (A * w[i]) / W = Q * w[i] + (R * w[i]) / W
    base[i]      = Q * w[i] + ((R * w[i]) div W)
    remainder[i] = (R * w[i]) mod W              // numerator of fractional part over W

  leftover = A - sum(base[i] for i in S)         // guaranteed 0 <= leftover < |S|

  // Deterministic ordering: largest remainder DESC, tie-break by ParticipantId ASC
  ordered = sort(S, by: (remainder[i] DESC, participantId[i] ASC))

  for idx in 0 .. (leftover - 1):
    base[ordered[idx]] += 1

  assert sum(base[i] for i in S) == A
  return base
```

**Why `0 <= leftover < |S|` always holds:**  
Since $\sum_{i \in S} \frac{A \cdot w_i}{W} = A \cdot \frac{\sum w_i}{W} = A$ and each $\text{base}_i = \lfloor (A \cdot w_i) / W \rfloor$ satisfies $0 \le \frac{A \cdot w_i}{W} - \text{base}_i < 1$, summing over all $|S|$ participants yields $0 \le A - \sum_{i \in S} \text{base}_i < |S|$.

#### The 4 Split Modes

1. **Equal split:**
   - Every participant $i \in S$ has weight $w_i = 1$ ($W = k$).
   - Reduces to $q = \lfloor A / k \rfloor$, $r = A \bmod k$. All fractional remainders are equal ($r / k$), so deterministic `ParticipantId ASC` tie-breaking assigns $q + 1$ to the first $r$ participants in canonical `ParticipantId` order and $q$ to the remaining $k - r$.
   - Sum check: $r(q + 1) + (k - r)q = kq + r = A$.

2. **Exact-amount split:**
   - Caller provides explicit integer minor-unit shares $o_i \in \mathbb{Z}_{\ge 0}$ for each $i \in S$.
   - Validation invariant: $\forall i \in S, o_i \ge 0$ and $\sum_{i \in S} o_i = A$. Invalid inputs MUST be rejected with a validation error before persisting.

3. **Percentage split (in integer basis points, `bps`):**
   - Caller provides integer basis points $w_i \in \mathbb{Z}_{\ge 0}$ where $100.00\% = 10{,}000\text{ bps}$ (0.01% resolution without floats).
   - Validation invariant: $\forall i \in S, w_i \ge 0$ and $\sum_{i \in S} w_i = 10{,}000$. Invalid inputs MUST be rejected.
   - Shares are computed via `allocateLargestRemainder(A, w)` with $W = 10{,}000$.

4. **Ratio / Shares split:**
   - Caller provides non-negative integer weights/shares $w_i \in \mathbb{Z}_{\ge 0}$ with $W = \sum_{i \in S} w_i > 0$.
   - Validation invariant: $\forall i \in S, w_i \ge 0$ and $W > 0$.
   - Shares are computed via `allocateLargestRemainder(A, w)`.

### 2.3 Ledger Event Semantics & Conservation Invariant Proof

A group ledger for currency $c$ is a sequence of validated events $e_1, e_2, \dots, e_T$:

- **Expense event:** Total $A \in \mathbb{Z}_{>0}$, paid vector $p \in \mathbb{Z}_{\ge 0}^P$ with $\sum_{i \in P} p_i = A$ (supporting both single-payer and multi-payer expenses), and allocated owed vector $o \in \mathbb{Z}_{\ge 0}^P$ with $\sum_{i \in P} o_i = A$ ($o_i = 0$ for $i \notin S$).
  $$\Delta b_i^{(c)} = p_i - o_i \quad \forall i \in P$$
- **Recorded settlement event (full or partial):** Payer $u \in P$ pays payee $v \in P$ ($u \neq v$) amount $s \in \mathbb{Z}_{>0}$ in currency $c$.
  $$\Delta b_u^{(c)} = +s, \qquad \Delta b_v^{(c)} = -s, \qquad \Delta b_k^{(c)} = 0 \text{ for } k \notin \{u, v\}$$

**Theorem 1 (Zero-Sum Conservation Invariant).** *For every currency $c$ and after every prefix $e_1, \dots, e_t$ of valid ledger events,*
$$\sum_{i \in P} b_i^{(c)} = 0.$$

**Proof (by induction on $t$):**
- **Base case ($t = 0$):** All balances initialize to $b_i^{(c)} = 0$, so $\sum_{i \in P} b_i^{(c)} = 0$.
- **Inductive step:** Assume $\sum_{i \in P} b_i^{(c)} = 0$ after event $t$.
  - If $e_{t+1}$ is an expense in currency $c$:
    $$\sum_{i \in P} \left(b_i^{(c)} + p_i - o_i\right) = \sum_{i \in P} b_i^{(c)} + \sum_{i \in P} p_i - \sum_{i \in P} o_i = 0 + A - A = 0.$$
  - If $e_{t+1}$ is a recorded settlement $(u \to v, s)$ in currency $c$:
    $$\sum_{i \in P} b_i^{\prime(c)} = \sum_{i \in P} b_i^{(c)} + (+s) + (-s) = 0.$$
  - If $e_{t+1}$ is in currency $c' \neq c$: $b^{(c)}$ is unchanged, so $\sum_{i \in P} b_i^{(c)} = 0$. $\blacksquare$

---

## 3. Layer 2 — Minimum-Transfer Settlement Problem

### 3.1 Formal Problem Statement & Partition Equivalence

Given a single currency's net balance vector after dropping zero-balance participants ($b_i = 0$), let $V = \{1, \dots, m\}$ be the $m$ active participants with non-zero balances $b_1, \dots, b_m \in \mathbb{Z} \setminus \{0\}$ such that $\sum_{i=1}^m b_i = 0$.

A **valid settlement plan** is a list of directed positive transfers $T = \{(u_\ell \to v_\ell, a_\ell)\}_{\ell=1}^{|T|}$ ($u_\ell \neq v_\ell$, $a_\ell \in \mathbb{Z}_{>0}$) such that every participant's post-settlement residual balance is zero:
$$\forall i \in V: \qquad b_i + \sum_{(i \to v, a) \in T} a - \sum_{(u \to i, a) \in T} a = 0.$$

The **Minimum-Transfer Settlement Problem** seeks a valid settlement plan $T$ minimizing $|T|$.

**Theorem 2 (Equivalence to Maximum Zero-Sum Partition).** *Let $k^*$ be the maximum integer such that $V$ can be partitioned into $k^*$ pairwise-disjoint non-empty subsets $S_1, \dots, S_{k^*}$ with $\sum_{i \in S_j} b_i = 0$ for all $j \in \{1, \dots, k^*\}$. Then the minimum number of transfers needed to settle $V$ is exactly:*
$$T_{\min} = m - k^*.$$

**Proof:**
1. **Lower bound ($|T| \ge m - k^*$):** Consider the undirected multigraph $G_T = (V, E_T)$ induced by any valid transfer list $T$. Let $C_1, \dots, C_k$ be its connected components. Because no transfer crosses between distinct components, flow conservation forces $\sum_{i \in C_j} b_i = 0$ for every component $C_j$, so $\{C_1, \dots, C_k\}$ is a valid zero-sum partition ($k \le k^*$). Every connected component $C_j$ requires at least $|C_j| - 1$ edges (a spanning tree), hence
   $$|T| = |E_T| \ge \sum_{j=1}^{k} (|C_j| - 1) = m - k \ge m - k^*.$$
2. **Upper bound ($T_{\min} \le m - k^*$):** Given any zero-sum partition $\{S_1, \dots, S_{k^*}\}$, each subset $S_j$ can be settled independently in at most $|S_j| - 1$ transfers: repeatedly match any debtor $u \in S_j$ ($b_u < 0$) with any creditor $v \in S_j$ ($b_v > 0$) for $\min(|b_u|, b_v)$. Each transfer zeroes at least one participant, and the final transfer zeroes the last two simultaneously (since $\sum_{i \in S_j} b_i = 0$). Summing over all $k^*$ subsets yields at most $\sum_{j=1}^{k^*} (|S_j| - 1) = m - k^*$ transfers. $\blacksquare$

**Immediate Bounds:** Since no active participant has $b_i = 0$, every zero-sum subset has cardinality $|S_j| \ge 2$. Therefore $1 \le k^* \le \lfloor m / 2 \rfloor$, which implies:
$$\left\lceil \frac{m}{2} \right\rceil \le T_{\min} \le m - 1.$$

### 3.2 NP-Hardness Proof Sketch

**Decision Problem (`ZERO-SUM-K-PARTITION`):** Given non-zero integers $b_1, \dots, b_m$ with $\sum_{i=1}^m b_i = 0$ and an integer $k \ge 1$, does there exist a valid settlement plan with at most $m - k$ transfers (equivalently, a partition into at least $k$ disjoint zero-sum subsets)?

1. **Weak NP-hardness (reduction from `PARTITION` / `SUBSET-SUM`):**
   - Given an instance of `PARTITION`: positive integers $a_1, \dots, a_n$ with $\sum_{i=1}^n a_i = 2S$.
   - Construct the balance instance $B = \{a_1, \dots, a_n, -S, -S\}$ ($m = n + 2$, $\sum B = 2S - 2S = 0$) and query $k = 2$ (at most $m - 2 = n$ transfers).
   - Every zero-sum subset must contain at least one negative balance; since $B$ has only two negative balances ($-S$ and $-S$), at most $k = 2$ zero-sum subsets are possible.
   - $B$ admits $k = 2$ zero-sum subsets if and only if $\{a_1, \dots, a_n\}$ can be partitioned into two subsets each summing to $S$. Thus `PARTITION` $\le_P$ `ZERO-SUM-K-PARTITION`.

2. **Strong NP-hardness (reduction from `3-PARTITION`):**
   - Given an instance of `3-PARTITION`: $3r$ positive integers $a_1, \dots, a_{3r}$ with $\sum_{i=1}^{3r} a_i = r \cdot S$ and $S/4 < a_i < S/2$ for all $i$.
   - Construct $B = \{a_1, \dots, a_{3r}, \underbrace{-S, \dots, -S}_{r \text{ copies}}\}$ ($m = 4r$, $\sum B = 0$) and query $k = r$ (at most $3r$ transfers).
   - Because there are only $r$ negative balances, achieving $k = r$ requires placing each $-S$ in its own zero-sum subset paired with positive elements summing to $S$. By $S/4 < a_i < S/2$, no 2 positives sum to $S$ and any 4 positives exceed $S$, so each subset must contain **exactly 3** elements from $\{a_i\}$, solving `3-PARTITION`.
   - Because `3-PARTITION` is **strongly NP-complete**, no polynomial-time algorithm—and not even a pseudo-polynomial algorithm in $\sum |b_i|$—can solve general instances unless $\text{P} = \text{NP}$.

**Consequence for Erwin:** Naive greedy settlement (repeatedly matching largest debtor with largest creditor) is **NOT** globally optimal and MUST NEVER be presented to users as minimum-transfer optimal.

### 3.3 Concrete Greedy Counterexample (Worked Step-by-Step)

Consider 6 participants in `EUR` (integer cents):

| Participant | `A` | `B` | `C` | `D` | `E` | `F` | Sum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Net Balance (cents) | `-1000` | `-500` | `+600` | `+400` | `+300` | `+200` | **`0`** |

Notice that all 6 magnitudes are distinct and **no exact opposing pair** ($b_i + b_j = 0$) exists.

#### Naive Greedy (Max-Debtor / Max-Creditor) — **5 Transfers (Suboptimal)**

| Step | Max Debtor | Max Creditor | Transfer | Remaining Non-Zero Balances |
| ---: | --- | --- | --- | --- |
| 1 | `A (-1000)` | `C (+600)` | `A -> C : 600` | `A: -400, B: -500, D: +400, E: +300, F: +200` |
| 2 | `B (-500)` | `D (+400)` | `B -> D : 400` | `A: -400, B: -100, E: +300, F: +200` |
| 3 | `A (-400)` | `E (+300)` | `A -> E : 300` | `A: -100, B: -100, F: +200` |
| 4 | `A (-100)` | `F (+200)` | `A -> F : 100` | `B: -100, F: +100` |
| 5 | `B (-100)` | `F (+100)` | `B -> F : 100` | *(all zero)* |

At Step 2, greedy pairs `B (-500)` with `D (+400)` because `|-500| > |-400|`, missing that `A (-400)` and `D (+400)` form an exact zero-sum completion of `{A, C, D}`. Greedy requires **5 transfers** ($m - 1$, the worst-case upper bound).

#### Exact Optimal Zero-Sum Partition — **4 Transfers (Provably Minimum)**

Partition into $k^* = 2$ disjoint zero-sum subsets:
- $S_1 = \{\text{A}: -1000,\ \text{C}: +600,\ \text{D}: +400\}$ (sum $= 0$) $\implies$ 2 transfers: `A -> C : 600`, `A -> D : 400`.
- $S_2 = \{\text{B}: -500,\ \text{E}: +300,\ \text{F}: +200\}$ (sum $= 0$) $\implies$ 2 transfers: `B -> E : 300`, `B -> F : 200`.

Verification of both transfer lists against original balances:
- `A`: $-1000 + 600 + 400 = 0$
- `B`: $-500 + 300 + 200 = 0$
- `C`: $+600 - 600 = 0$
- `D`: $+400 - 400 = 0$
- `E`: $+300 - 300 = 0$
- `F`: $+200 - 200 = 0$

Total optimal transfers $= m - k^* = 6 - 2 = \mathbf{4 < 5}$.

---

## 4. Two-Tier Settlement Solver Design

The solver runs **independently per currency** $c$ and follows a three-stage pipeline:
**Stage 0 (Optimality-Preserving Preprocessing) $\to$ Tier 1 (Exact Bitmask DP) or Tier 2 (Bounded Deterministic Heuristic).**

### 4.1 Stage 0: Optimality-Preserving Preprocessing

1. **Drop zero-balance participants:** Remove all $i$ with $b_i = 0$. Let $m_{\text{active}}$ be the count of remaining non-zero participants.
   - If $m_{\text{active}} = 0$, return immediately with `transfers: []`, `transferCount: 0`, `upperBound: 0`, `optimality: exact_optimal`.
2. **Exact opposing pair cancellation:** Sort active participants by `ParticipantId ASC`. For each debtor $u$ ($b_u < 0$), if there is an unmatched creditor $v$ with $b_v = -b_u$ (pick the smallest `ParticipantId` among ties), emit transfer `(u -> v, -b_u)` and remove both $u$ and $v$.

**Lemma 3 (Exact Pair Cancellation Preserves Global Optimality).** *If $b_i + b_j = 0$ ($i \neq j$, $b_i \neq 0$), then there exists a maximum-cardinality zero-sum partition $\mathcal{P}^*$ containing the 2-element subset $\{i, j\}$.*

**Proof:**
1. Let $\mathcal{P}$ be any optimal zero-sum partition of size $k^*$. If $\{i, j\} \in \mathcal{P}$, we are done.
2. If $i, j$ belong to the same subset $A \in \mathcal{P}$ with $|A| > 2$, then $A \setminus \{i, j\}$ is non-empty and sums to $0 - (b_i + b_j) = 0$, so replacing $A$ by $\{\{i, j\}, A \setminus \{i, j\}\}$ yields $k^* + 1$ zero-sum subsets, contradicting optimality of $k^*$.
3. Otherwise $i \in A$ and $j \in B$ for distinct $A, B \in \mathcal{P}$. Let $C = (A \cup B) \setminus \{i, j\}$. Then $\sum_{x \in C} b_x = 0 + 0 - (b_i + b_j) = 0$, and $C \neq \emptyset$ (since $A$ must contain at least one element besides $i$ to sum to $0$, and $j \notin A$). Replacing $\{A, B\}$ with $\{\{i, j\}, C\}$ yields a valid zero-sum partition of the **same** cardinality $k^*$ containing $\{i, j\}$. $\blacksquare$

*(Note: Unlike pairs, greedily cancelling a 3-element zero-sum triple does **not** preserve optimality in general, so triple/quad peeling is strictly confined to Tier 2.)*

Let $N_{\text{rem}}$ be the number of active participants remaining after Stage 0.
- If $N_{\text{rem}} = 0$: all active balances were settled by exact pairs $\implies$ return `optimality: exact_optimal`.
- If $N_{\text{rem}} \le N_{\text{exact}}$: dispatch to **Tier 1 (Exact Solver)** $\implies$ `optimality: exact_optimal`.
- If $N_{\text{rem}} > N_{\text{exact}}$: dispatch to **Tier 2 (Bounded Deterministic Heuristic)** $\implies$ `optimality: bounded_heuristic`.

### 4.2 Cutoff Rationale: `N_exact = 14`

We fix **`N_exact = 14`** (applied to $N_{\text{rem}}$ *after* Stage 0 preprocessing).

| $N_{\text{rem}}$ | States ($2^N$) | DP Transitions ($N \cdot 2^{N-1}$) | Typed-Array Memory (`Int64` + `Uint8` + `Uint16`) | Estimated Dart AOT Latency (mobile CPU) |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 1,024 | 5,120 | 11 KiB | < 0.2 ms |
| 12 | 4,096 | 24,576 | 44 KiB | < 0.8 ms |
| **14** | **16,384** | **114,688** | **176 KiB** | **< 5 ms** (typically 1–2 ms) |
| 16 | 65,536 | 524,288 | 704 KiB | ~10–15 ms |
| 18 | 262,144 | 2,359,296 | 2.75 MiB | ~50–90 ms (frame drops) |
| 20 | 1,048,576 | 10,485,760 | 11.0 MiB | > 250 ms |

**Rationale:**
- At $N_{\text{exact}} = 14$, the exact bitmask DP fits comfortably inside L2 cache (`176 KiB`) and completes in `< 5 ms` synchronously on all 5 Flutter targets (well below the `16.6 ms` 60fps frame budget).
- Because Stage 0 removes settled participants and exact opposing pairs first, real-world groups of 16–22+ people often reduce to $N_{\text{rem}} \le 14$ and still receive a provably optimal solution.
- Using $O(N \cdot 2^N)$ bitmask DP ($14 \cdot 2^{14} = 229{,}376$ asymptotic bound; $14 \cdot 2^{13} = 114{,}688$ exact single-bit transitions) rather than $O(3^N)$ submask enumeration ($3^{14} = 4{,}782{,}969$) achieves a ~21× speedup on the asymptotic bound ($4{,}782{,}969 / 229{,}376 \approx 20.9\times$, and ~42× on exact transition count $4{,}782{,}969 / 114{,}688 \approx 41.7\times$) at $N = 14$.

### 4.3 Tier 1: Exact Bitmask DP Solver (`N_rem <= 14`)

**Key insight:** Any partition of a mask $M$ into $k$ disjoint zero-sum subsets $S_1, \dots, S_k$ corresponds to a nested chain of prefix unions $\emptyset = Z_0 \subset Z_1 \subset \dots \subset Z_k = M$ where every $Z_j = S_1 \cup \dots \cup S_j$ has `subsetSum[Z_j] == 0`. Conversely, any single-bit path from $0$ to $M$ visiting $k$ non-empty zero-sum masks defines $k$ disjoint non-empty zero-sum subsets $S_j = Z_j \setminus Z_{j-1}$ because $\sum_{x \in S_j} b_x = \text{subsetSum}[Z_j] - \text{subsetSum}[Z_{j-1}] = 0$. Therefore, single-bit transitions compute the exact maximum zero-sum partition cardinality in $O(N \cdot 2^N)$ time!

```text
function solveTier1Exact(remParticipants[0..n-1], remBalances[0..n-1]):
  // Precondition: 2 <= n <= 14, all remBalances[i] != 0, sum(remBalances) == 0,
  //               remParticipants sorted by ParticipantId ASC.
  M = 1 << n
  subsetSum = Int64Array(M)     // initialized to 0
  dp        = Uint8Array(M)     // dp[mask] = max zero-sum prefix count in mask
  parent    = Uint16Array(M)    // predecessor mask (mask ^ (1 << chosenBit))

  for mask in 1 .. (M - 1):
    lsb = mask & -mask
    bit = trailingZeros(lsb)
    subsetSum[mask] = subsetSum[mask ^ lsb] + remBalances[bit]

    best = -1
    bestPrev = 0
    iter = mask
    while iter != 0:
      b = iter & -iter
      prev = mask ^ b
      // Strict '>' preserves deterministic lowest-bit tie-breaking
      if dp[prev] > best:
        best = dp[prev]
        bestPrev = prev
      iter ^= b

    dp[mask] = best + (1 if subsetSum[mask] == 0 else 0)
    parent[mask] = bestPrev

  // Reconstruct nested chain of zero-sum masks from (M - 1) down to 0
  zeroChain = []
  cur = M - 1
  while cur != 0:
    if subsetSum[cur] == 0:
      zeroChain.append(cur)
    cur = parent[cur]
  zeroChain.append(0)

  // Each consecutive difference zeroChain[i] ^ zeroChain[i+1] is an irreducible zero-sum subset
  transfers = []
  for i in 0 .. (len(zeroChain) - 2):
    subMask = zeroChain[i] ^ zeroChain[i + 1]
    subBalances = { remParticipants[b]: remBalances[b] for b in 0..(n-1) if (subMask >> b) & 1 }
    // Settle each irreducible subset in |subBalances| - 1 transfers deterministically
    transfers.extend(settleDeterministicGreedy(subBalances))

  return transfers  // Total transfers across Tier 1 == n - dp[M - 1]
```

**Complexity:**
- Time: $O(N \cdot 2^N)$ with $N \le 14 \implies \le 114{,}688$ transitions.
- Space: $O(2^N)$ (`176 KiB` at $N = 14$).
- Determinism: Canonical `ParticipantId ASC` input ordering + strict `>` tie-breaking in DP + deterministic greedy within each irreducible subset guarantees identical output across all platforms and runs.

### 4.4 Tier 2: Bounded Deterministic Heuristic (`N_rem > 14`)

When $N_{\text{rem}} > 14$ after Stage 0, exact exponential search is avoided. Tier 2 runs a strictly bounded, deterministic 3-step pipeline:

1. **Stage 0 exact pair cancellation** (already completed before Tier 2 dispatch).
2. **Bounded small-subset zero-sum peeling (`k = 3`, then `k = 4`):**
   - With participants sorted by `ParticipantId ASC`, scan combinations of size `k = 3` (triples) and then `k = 4` (quads) in lexicographic order up to a hard budget of `MAX_SUBSET_CHECKS = 5,000` sum evaluations.
   - Whenever a zero-sum subset $S$ of size $k$ is found, immediately settle $S$ in $k - 1$ transfers via `settleDeterministicGreedy(S)`, remove its members from the active pool, and restart the scan for size $k$ (still counting toward the same `5,000`-check budget).
   - If removing peeled subsets reduces the remaining active count to `0`, stop; otherwise proceed to Step 3.
3. **Deterministic max-creditor / max-debtor fallback:**
   - Settle all remaining balances using `settleDeterministicGreedy`:

```text
function settleDeterministicGreedy(balances):
  active = { id: bal for (id, bal) in balances if bal != 0 }
  transfers = []
  while active is not empty:
    // Largest creditor (balance DESC, tie-break ParticipantId ASC)
    cId = argmax(id in active where active[id] > 0, key: (active[id], -lexOrder(id)))
    // Largest debtor (|balance| DESC, tie-break ParticipantId ASC)
    dId = argmax(id in active where active[id] < 0, key: (-active[id], -lexOrder(id)))

    amount = min(active[cId], -active[dId])
    transfers.append({ from: dId, to: cId, amount: amount })

    active[dId] += amount
    active[cId] -= amount
    if active[dId] == 0: delete active[dId]
    if active[cId] == 0: delete active[cId]
  return transfers
```

**Complexity & Guarantees of Tier 2:**
- Time: $O(\text{MAX\_SUBSET\_CHECKS} + N_{\text{rem}}^2)$ with `MAX_SUBSET_CHECKS = 5,000` $\implies$ `< 2 ms` even for $N = 100$.
- Space: $O(N_{\text{rem}})$.
- Conservation: Every peeled subset sums to $0$ and the final greedy fallback zeroes every remaining participant, guaranteeing `residual[i] == 0` for all $i$.
- Transfer-count bound: Always satisfies `transferCount <= m_active - 1` (`upperBound`), and typically achieves substantially fewer transfers when pairs/triples/quads exist.

### 4.5 Explicit Optimality Metadata Contract

Every solver invocation for currency $c$ MUST return a structured result object with explicit optimality metadata so the UI never overclaims optimality on large groups:

```json
{
  "currency": "EUR",
  "transfers": [
    { "from": "A", "to": "C", "amountMinor": 600 },
    { "from": "A", "to": "D", "amountMinor": 400 },
    { "from": "B", "to": "E", "amountMinor": 300 },
    { "from": "B", "to": "F", "amountMinor": 200 }
  ],
  "optimality": "exact_optimal",
  "transferCount": 4,
  "upperBound": 5
}
```

| Field | Type | Semantics |
| --- | --- | --- |
| `currency` | `CurrencyCode` (ISO 4217 string) | Currency of all `amountMinor` values in `transfers`. |
| `transfers` | `List<{from, to, amountMinor}>` | Directed positive minor-unit transfers (`from != to`, `amountMinor > 0`). |
| `optimality` | `exact_optimal \| bounded_heuristic` *(Dart enum in `#31`: `SettlementOptimality.exactOptimal \| SettlementOptimality.boundedHeuristic`)* | `exact_optimal` iff $m_{\text{active}} = 0$ or $N_{\text{rem}} \le 14$; `bounded_heuristic` iff $N_{\text{rem}} > 14$ (even if Tier 2 happens to peel all subsets). |
| `transferCount` | `int` | `transfers.length`. Always satisfies `0 <= transferCount <= upperBound`. |
| `upperBound` | `int` | `m_active == 0 ? 0 : m_active - 1` (the trivial spanning-tree upper bound on active non-zero participants). |

---

## 5. Verifiable Test Vectors (Integer Minor Units)

All amounts are exact integer minor units. Downstream unit tests in `#30` and `#31` MUST implement and assert every vector below.

### TV1: Greedy Counterexample (Exact Solver Beats Naive Greedy)

- **Currency:** `EUR` (cents)
- **Input Net Balances:** `{A: -1000, B: -500, C: +600, D: +400, E: +300, F: +200}`
  - Conservation check: $-1000 - 500 + 600 + 400 + 300 + 200 = 0$.
  - Active count: $m_{\text{active}} = 6$, exact pairs: $0$, $N_{\text{rem}} = 6 \le 14$.
- **Naive Greedy Baseline (suboptimal):** 5 transfers (`A->C: 600`, `B->D: 400`, `A->E: 300`, `A->F: 100`, `B->F: 100`).
- **Expected Tier 1 Exact Result:**
  - `optimality`: `exact_optimal`
  - `transferCount`: `4` (strictly `< 5`), `upperBound`: `5`
  - `transfers`: `[(A -> C, 600), (A -> D, 400), (B -> E, 300), (B -> F, 200)]`
  - Residual check: all 6 participants $= 0$.

### TV2: Single-Cent Remainder Split Across 3 Participants (`100` RSD Minor Units)

- **Currency:** `RSD` (para, exponent 2; `100` para $= 1.00$ RSD)
- **Expense:** Total `100` paid by `p1`; **Equal split** across `[p1, p2, p3]`.
- **Expected Layer 1 Split Allocation:** `{p1: 34, p2: 33, p3: 33}` (sum $= 100$; `+1` remainder goes to `p1` by canonical `ParticipantId ASC` tie-break).
- **Expected Layer 1 Net Balances:** `{p1: +66, p2: -33, p3: -33}` (sum $= +66 - 33 - 33 = 0$).
- **Expected Layer 2 Result:**
  - `optimality`: `exact_optimal`, `transferCount`: `2`, `upperBound`: `2`
  - `transfers`: `[(p2 -> p1, 33), (p3 -> p1, 33)]`
  - Residual check: `p1: +66 - 33 - 33 = 0`, `p2: -33 + 33 = 0`, `p3: -33 + 33 = 0`.

### TV3: Multi-Currency Group (`RSD` + `EUR` Strictly Separate)

- **Participants:** `[p1, p2, p3]`
- **Expense 1 (`RSD`):** Total `3000` para (`30.00 RSD`) paid by `p1`, **Equal split** across `[p1, p2, p3]` $\implies$ shares `{p1: 1000, p2: 1000, p3: 1000}`.
- **Expense 2 (`EUR`):** Total `2000` cents (`20.00 EUR`) paid by `p2`, **Exact split** `{p1: 1200, p2: 800}` (sum $= 2000$).
- **Expected Layer 1 Net Balances (NO cross-currency netting):**
  - `RSD`: `{p1: +2000, p2: -1000, p3: -1000}` (sum $= 0$)
  - `EUR`: `{p1: -1200, p2: +1200, p3: 0}` (sum $= 0$)
- **Expected Layer 2 Results (independent per currency):**
  - `RSD`: `optimality: exact_optimal`, `transferCount: 2`, `upperBound: 2`, `transfers: [(p2 -> p1, 1000), (p3 -> p1, 1000)]`.
  - `EUR`: `p3` dropped in Stage 0; exact pair `(p1, p2)` cancelled $\implies$ `optimality: exact_optimal`, `transferCount: 1`, `upperBound: 1`, `transfers: [(p1 -> p2, 1200)]`.

### TV4: Already-Settled Group

- **Currency:** `RSD`
- **Input Net Balances:** `{p1: 0, p2: 0, p3: 0}` (sum $= 0$, $m_{\text{active}} = 0$).
- **Expected Layer 2 Result:**
  - `optimality`: `exact_optimal`
  - `transferCount`: `0`, `upperBound`: `0`
  - `transfers`: `[]`

### TV5: Partial Settlement Already Recorded Before Solving

- **Currency:** `EUR` (cents)
- **Expense 1:** Total `12000` (`120.00 EUR`) paid by `p1`, **Ratio/Shares split** `{p1: 1, p2: 2, p3: 1}` ($W = 4$).
  - Shares: `{p1: 3000, p2: 6000, p3: 3000}` (sum $= 12000$).
  - Pre-settlement balances: `{p1: +9000, p2: -6000, p3: -3000}` (sum $= 0$).
- **Recorded Partial Settlement:** `p2 -> p1` for `2500` cents.
  - Post-partial-settlement balances: `{p1: +6500, p2: -3500, p3: -3000}` (sum $= +6500 - 3500 - 3000 = 0$).
- **Expected Layer 2 Result (on post-settlement balances):**
  - `optimality`: `exact_optimal`, `transferCount`: `2`, `upperBound`: `2`
  - `transfers`: `[(p2 -> p1, 3500), (p3 -> p1, 3000)]`
  - Residual check: `p1: +6500 - 3500 - 3000 = 0`, `p2: -3500 + 3500 = 0`, `p3: -3000 + 3000 = 0`.

### TV6: Large Group (`N = 16 > N_exact = 14`) Triggering `bounded_heuristic`

- **Currency:** `EUR` (cents)
- **Input Net Balances (16 active participants, 0 exact pairs, so $N_{\text{rem}} = 16 > 14$):**

| ID | Balance | ID | Balance | ID | Balance | ID | Balance |
| --- | ---: | --- | ---: | --- | ---: | --- | ---: |
| `p01` | `-1000` | `p05` | `+700` | `p09` | `+500` | `p13` | `-1500` |
| `p02` | `+600` | `p06` | `+400` | `p10` | `-1400` | `p14` | `-200` |
| `p03` | `+400` | `p07` | `-1300` | `p11` | `+900` | `p15` | `+950` |
| `p04` | `-1100` | `p08` | `+800` | `p12` | `+500` | `p16` | `+750` |

- **Conservation check:**
  - Negatives: $-1000 - 1100 - 1300 - 1400 - 1500 - 200 = -6500$.
  - Positives: $+600 + 400 + 700 + 400 + 800 + 500 + 900 + 500 + 950 + 750 = +6500$.
  - Total sum: $-6500 + 6500 = 0$.
- **Stage 0:** 0 zeros, 0 exact pairs $\implies N_{\text{rem}} = 16 > N_{\text{exact}} = 14$ $\implies$ dispatches to **Tier 2**.
- **Expected Tier 2 Result:**
  - `optimality`: `bounded_heuristic` (MUST NOT report `exact_optimal`)
  - `upperBound`: `15` ($16 - 1$)
  - Tier 2 peels 4 zero-sum triples (`{p01, p02, p03}`, `{p04, p05, p06}`, `{p07, p08, p09}`, `{p10, p11, p12}`) and 1 zero-sum quad (`{p13, p14, p15, p16}`), emitting **11 transfers** (`11 <= 15`):
    1. `p01 -> p02 : 600`
    2. `p01 -> p03 : 400`
    3. `p04 -> p05 : 700`
    4. `p04 -> p06 : 400`
    5. `p07 -> p08 : 800`
    6. `p07 -> p09 : 500`
    7. `p10 -> p11 : 900`
    8. `p10 -> p12 : 500`
    9. `p13 -> p15 : 950`
    10. `p13 -> p16 : 550`
    11. `p14 -> p16 : 200`
  - Residual check: every participant `p01..p16` settles to exact `0` (e.g., `p13`: $-1500 + 950 + 550 = 0$, `p14`: $-200 + 200 = 0$, `p15`: $+950 - 950 = 0$, `p16`: $+750 - 550 - 200 = 0$).

### TV7: Percentage Split in Basis Points with Non-Trivial Largest-Remainder Rounding

- **Currency:** `EUR` (cents)
- **Expense:** Total `1001` cents (`10.01 EUR`) paid by `p1`; **Percentage split** `{p1: 5000 bps (50.00%), p2: 3333 bps (33.33%), p3: 1667 bps (16.67%)}` (sum $= 10{,}000\text{ bps}$).
- **Exact Intermediate Calculation:**
  - `p1`: $1001 \times 5000 / 10000 = 500$, remainder $5000 / 10000$
  - `p2`: $1001 \times 3333 / 10000 = 333$, remainder $6333 / 10000$
  - `p3`: $1001 \times 1667 / 10000 = 166$, remainder $8667 / 10000$
  - Sum of floors $= 500 + 333 + 166 = 999$; leftover $r = 1001 - 999 = 2$.
  - Top 2 remainders: `p3 (8667)` and `p2 (6333)` each receive `+1`.
- **Expected Layer 1 Split Allocation:** `{p1: 500, p2: 334, p3: 167}` (sum $= 1001$).
- **Expected Layer 1 Net Balances:** `{p1: +501, p2: -334, p3: -167}` (sum $= +501 - 334 - 167 = 0$).
- **Expected Layer 2 Result:** `optimality: exact_optimal`, `transferCount: 2`, `upperBound: 2`, `transfers: [(p2 -> p1, 334), (p3 -> p1, 167)]`.

---

## 6. Downstream Testable Invariants for `#30` & `#31`

### Invariants for `#30` (Layer 1 — Shared Expenses & Zero-Sum Balances)

1. **Zero-Sum Conservation:** For every group, every currency $c$, and every sequence of expenses and settlements, `balances[c].values.fold(0, (a, b) => a + b) == 0`.
2. **Integer-Only Arithmetic:** All stored amounts, split shares, basis points, weights, and net balances use `int` minor units; zero `double` values in domain balance calculations.
3. **Allocation Completeness & Determinism:** Across equal, exact, percentage (`bps`), and ratio/shares modes, `sum(allocatedShares) == expense.totalMinor`, every share is `>= 0`, and permuting input participant order produces the exact same allocation (canonical `ParticipantId ASC` tie-breaking).
4. **Strict Input Validation:** Rejects exact splits where `sum(shares) != total`, percentage splits where `sum(bps) != 10000`, ratio splits where `sum(weights) <= 0`, negative shares/weights, non-positive expense totals, and payer sums `!= total`.
5. **Multi-Currency Isolation:** Adding an expense in currency $c_2$ MUST leave all balances in currency $c_1 \neq c_2$ bit-for-bit unchanged.
6. **Personal Ledger Opt-In Isolation:** Recording a shared expense updates the user's personal expense ledger only when explicitly opted in, preventing silent double-counting.

### Invariants for `#31` (Layer 2 — Two-Tier Settlement Solver & Settle-Up Flow)

1. **Post-Settlement Zero-Residual Invariant:** For every solver output (both Tier 1 and Tier 2), applying all `transfers` to the input balances yields `residual[i] == 0` for every participant $i$.
2. **Transfer Validity:** Every emitted transfer has `amountMinor > 0`, `from != to`, `from` starts with a negative balance, and `to` starts with a positive balance (no circular or self-transfers).
3. **Transfer-Count Upper Bound:** `result.transferCount == result.transfers.length <= result.upperBound` where `upperBound == (m_active == 0 ? 0 : m_active - 1)`.
4. **Tier 1 Provable Optimality:** For all inputs with $N_{\text{rem}} \le 14$, `result.optimality == exactOptimal` and `result.transferCount` equals the brute-force minimum transfer count (verified on TV1 and randomized small-group property tests).
5. **Tier 2 Honest Disclosure & Bounded Runtime:** For all inputs with $N_{\text{rem}} > 14$ (including TV6 with $N = 16$ and stress tests up to $N = 100$), `result.optimality == boundedHeuristic`, execution is deterministic across repeated calls, and runtime stays within bounded linear/fixed-budget limits.
6. **Test Vector Compliance:** All 7 test vectors (TV1–TV7) pass verbatim in unit tests under `app/test/features/splits/`.
7. **Confirmation Atomicity:** Cancelling the Settle Up confirmation form writes zero settlement records and leaves balances unchanged; confirming a partial or full settlement persists a valid settlement event and immediately recomputes remaining balances and suggestions.
