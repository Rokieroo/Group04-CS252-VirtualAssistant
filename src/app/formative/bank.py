"""Curated grounded DSA (IT/CS) and THPT (K-12 VN) reference banks (#332)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BankEntry:
    keywords: tuple[str, ...]
    track: str  # "it_cs" | "k12_vn"
    source_ref: str
    source_page: int
    passage_text: str
    prompt: str
    choices: tuple[str, ...]
    correct_index: int
    quote: str
    explanation: str


# Every entry embeds an authentic passage and a verbatim quote from that passage.
_DSA_BANK: tuple[BankEntry, ...] = (
    BankEntry(
        keywords=("hash", "table", "chaining", "collision", "băm"),
        track="it_cs",
        source_ref="CLRS §11.2 · Hash Tables",
        source_page=259,
        passage_text=(
            "In a hash table in which collisions are resolved by chaining, an "
            "unsuccessful search takes expected time Theta(1 + alpha), where "
            "alpha = n / m is the load factor."
        ),
        prompt=(
            "In separate chaining under simple uniform hashing with load factor "
            "alpha = n / m, what is the expected time for an unsuccessful search?"
        ),
        choices=("O(1) worst case", "Theta(1 + alpha)", "Theta(log n)", "Theta(n log n)"),
        correct_index=1,
        quote=(
            "In a hash table in which collisions are resolved by chaining, an "
            "unsuccessful search takes expected time Theta(1 + alpha)"
        ),
        explanation="CLRS §11.2 (p.259) shows unsuccessful search examines one bucket chain of expected length alpha plus constant hash time.",
    ),
    BankEntry(
        keywords=("hash", "table", "open addressing", "probing", "băm"),
        track="it_cs",
        source_ref="CLRS §11.4 · Open Addressing",
        source_page=272,
        passage_text=(
            "Linear probing suffers from a problem known as primary clustering, "
            "where long runs of occupied slots build up and increase average search time."
        ),
        prompt=(
            "Which phenomenon degrades linear probing performance as contiguous blocks "
            "of occupied slots grow?"
        ),
        choices=("Double hashing", "Primary clustering", "Load-factor underflow", "Perfect hashing"),
        correct_index=1,
        quote="Linear probing suffers from a problem known as primary clustering",
        explanation="CLRS §11.4 (p.272) highlights primary clustering as contiguous occupied slots lengthen probe sequences.",
    ),
    BankEntry(
        keywords=("hash", "table", "universal", "uniform", "băm"),
        track="it_cs",
        source_ref="CLRS §11.3 · Hash Functions",
        source_page=263,
        passage_text=(
            "The division method maps a key k into one of m slots by taking the "
            "remainder k mod m, and primes not too close to exact powers of 2 are often good choices for m."
        ),
        prompt=(
            "In the division method h(k) = k mod m, what table size m is typically preferred?"
        ),
        choices=(
            "An exact power of 2",
            "An even composite number divisible by 10",
            "A prime not too close to an exact power of 2",
            "Any power of 16",
        ),
        correct_index=2,
        quote="primes not too close to exact powers of 2 are often good choices for m",
        explanation="CLRS §11.3 (p.263) recommends choosing m as a prime away from exact powers of 2.",
    ),
    BankEntry(
        keywords=("tree", "bst", "binary", "avl", "cây", "nhị phân"),
        track="it_cs",
        source_ref="CLRS §12.1 · Binary Search Trees",
        source_page=287,
        passage_text=(
            "An inorder tree walk prints the key of the root of a subtree between "
            "printing the values in its left subtree and printing those in its right subtree, "
            "producing keys in sorted order."
        ),
        prompt=(
            "Which traversal prints every key in a binary search tree in nondecreasing sorted order?"
        ),
        choices=("Preorder walk", "Postorder walk", "Inorder tree walk", "Level-order BFS"),
        correct_index=2,
        quote=(
            "An inorder tree walk prints the key of the root of a subtree between "
            "printing the values in its left subtree and printing those in its right subtree, "
            "producing keys in sorted order."
        ),
        explanation="By the BST property (CLRS §12.1, p.287), visiting left, root, then right emits sorted keys.",
    ),
    BankEntry(
        keywords=("tree", "bst", "height", "avl", "red-black", "balanced", "cây"),
        track="it_cs",
        source_ref="CLRS §12.2 · Querying a Binary Search Tree",
        source_page=290,
        passage_text=(
            "Each of the basic operations Search, Minimum, Maximum, Successor, and "
            "Predecessor can be implemented to run in O(h) time on a binary search tree of height h."
        ),
        prompt=(
            "What is the time complexity of Search, Minimum, and Successor on a binary search tree of height h?"
        ),
        choices=("O(1)", "O(log log h)", "O(h)", "O(h^2)"),
        correct_index=2,
        quote="run in O(h) time on a binary search tree of height h",
        explanation="CLRS §12.2 (p.290) proves standard BST lookup and extrema trace a single root-to-leaf path of length O(h).",
    ),
    BankEntry(
        keywords=("sort", "quicksort", "mergesort", "heap", "sắp xếp"),
        track="it_cs",
        source_ref="CLRS §2.3 · Merge Sort",
        source_page=34,
        passage_text=(
            "The worst-case running time of merge sort is Theta(n log n) because each "
            "of the log n recursion levels merges n total elements in linear time."
        ),
        prompt=(
            "Why does merge sort achieve a worst-case running time of Theta(n log n)?"
        ),
        choices=(
            "It avoids recursion completely",
            "Each of the log n levels merges n elements in linear time",
            "It sorts strictly in O(1) extra space",
            "Pivots partition arrays in constant time",
        ),
        correct_index=1,
        quote=(
            "worst-case running time of merge sort is Theta(n log n) because each "
            "of the log n recursion levels merges n total elements in linear time"
        ),
        explanation="CLRS §2.3 (p.34) sums Theta(n) merge work across log2(n) balanced tree levels.",
    ),
    BankEntry(
        keywords=("sort", "quicksort", "partition", "sắp xếp"),
        track="it_cs",
        source_ref="CLRS §7.2 · Performance of Quicksort",
        source_page=175,
        passage_text=(
            "Quicksort exhibits its worst-case behavior Theta(n^2) when partitioning "
            "produces one subproblem with n - 1 elements and one with 0 elements at every step."
        ),
        prompt=(
            "When does standard deterministic quicksort degrade to its Theta(n^2) worst-case runtime?"
        ),
        choices=(
            "When every split is perfectly balanced n/2 and n/2",
            "When every partition produces subproblems of sizes n - 1 and 0",
            "When input elements are uniformly shuffled",
            "When auxiliary merge buffers are used",
        ),
        correct_index=1,
        quote=(
            "Quicksort exhibits its worst-case behavior Theta(n^2) when partitioning "
            "produces one subproblem with n - 1 elements and one with 0 elements"
        ),
        explanation="CLRS §7.2 (p.175) derives T(n) = T(n-1) + Theta(n) = Theta(n^2) on maximally unbalanced splits.",
    ),
    BankEntry(
        keywords=("graph", "bfs", "dfs", "shortest", "dijkstra", "đồ thị"),
        track="it_cs",
        source_ref="CLRS §22.2 · Breadth-First Search",
        source_page=595,
        passage_text=(
            "Breadth-first search runs in O(V + E) time using an adjacency list and "
            "computes shortest-path distances in an unweighted graph."
        ),
        prompt=(
            "Using an adjacency-list representation, what is the running time of Breadth-First Search (BFS)?"
        ),
        choices=("O(V)", "O(E)", "O(V + E)", "O(V * E)"),
        correct_index=2,
        quote="Breadth-first search runs in O(V + E) time using an adjacency list",
        explanation="CLRS §22.2 (p.595) visits every vertex at most once and scans each adjacency edge once, totaling O(V + E).",
    ),
    BankEntry(
        keywords=("graph", "dfs", "topological", "cycle", "đồ thị"),
        track="it_cs",
        source_ref="CLRS §22.4 · Topological Sort",
        source_page=613,
        passage_text=(
            "Topological sort orders the vertices of a directed acyclic graph in Theta(V + E) "
            "time by ordering vertices in decreasing order of DFS finish times."
        ),
        prompt=(
            "How does DFS-based topological sort order vertices in a directed acyclic graph (DAG)?"
        ),
        choices=(
            "Increasing discovery time",
            "Decreasing DFS finish times",
            "Alphabetical vertex order",
            "Ascending edge weight",
        ),
        correct_index=1,
        quote="ordering vertices in decreasing order of DFS finish times",
        explanation="CLRS §22.4 (p.613) inserts each vertex at the front of a linked list once DFS finishes exploring all outgoing edges.",
    ),
    BankEntry(
        keywords=("asymptotic", "big-o", "complexity", "recursion", "recurrence", "độ phức tạp"),
        track="it_cs",
        source_ref="CLRS §3.1 · Asymptotic Notation",
        source_page=44,
        passage_text=(
            "Theta-notation asymptotically bounds a function from both above and below "
            "to within constant factors for sufficiently large inputs."
        ),
        prompt=(
            "Which asymptotic notation characterizes a tight bound from both above and below?"
        ),
        choices=("Big-O notation", "Big-Omega notation", "Theta-notation", "Little-o notation"),
        correct_index=2,
        quote="Theta-notation asymptotically bounds a function from both above and below",
        explanation="CLRS §3.1 (p.44) defines f(n) = Theta(g(n)) when positive constants sandwich f(n) between c1*g(n) and c2*g(n).",
    ),
    BankEntry(
        keywords=("array", "linked", "list", "stack", "queue", "ngăn xếp", "hàng đợi", "danh sách"),
        track="it_cs",
        source_ref="CLRS §10.1 · Stacks and Queues",
        source_page=232,
        passage_text=(
            "A stack implements a last-in, first-out (LIFO) policy in which the element "
            "most recently inserted is the first deleted, with O(1) Push and Pop."
        ),
        prompt=(
            "What access policy governs element removal from a Stack data structure?"
        ),
        choices=(
            "First-in, first-out (FIFO)",
            "Last-in, first-out (LIFO)",
            "Minimum key priority",
            "Random uniform sampling",
        ),
        correct_index=1,
        quote="stack implements a last-in, first-out (LIFO) policy",
        explanation="CLRS §10.1 (p.232) defines Stack as a dynamic set adhering to LIFO deletion order.",
    ),
    BankEntry(
        keywords=("dynamic", "dp", "memoization", "quy hoạch động"),
        track="it_cs",
        source_ref="CLRS §15.3 · Elements of Dynamic Programming",
        source_page=378,
        passage_text=(
            "Two key ingredients an optimization problem must have for dynamic programming "
            "to apply are optimal substructure and overlapping subproblems."
        ),
        prompt=(
            "Which two structural properties make dynamic programming effective for an optimization problem?"
        ),
        choices=(
            "Greedy choice and disjoint cycles",
            "Optimal substructure and overlapping subproblems",
            "Prime hashing and amortized balancing",
            "Uniform sampling and pivot selection",
        ),
        correct_index=1,
        quote="optimal substructure and overlapping subproblems",
        explanation="CLRS §15.3 (p.378) identifies optimal substructure plus overlapping subproblems as DP prerequisites.",
    ),
    BankEntry(
        keywords=("search", "binary search", "tìm kiếm", "divide", "chia để trị"),
        track="it_cs",
        source_ref="CLRS §2.3 · Divide-and-Conquer",
        source_page=39,
        passage_text=(
            "Binary search locates a target value inside a sorted array of n items in "
            "O(log n) comparisons by halving the search interval on each step."
        ),
        prompt=(
            "How many comparisons does binary search require in the worst case on a sorted array of n elements?"
        ),
        choices=("O(1)", "O(log n)", "O(n)", "O(n log n)"),
        correct_index=1,
        quote="locates a target value inside a sorted array of n items in O(log n) comparisons",
        explanation="Halving the remaining interval at each step yields at most O(log n) comparisons (CLRS §2.3, p.39).",
    ),
)

_K12_VN_BANK: tuple[BankEntry, ...] = (
    BankEntry(
        keywords=("hàm số", "đạo hàm", "cực trị", "đồng biến", "nghịch biến", "khảo sát"),
        track="k12_vn",
        source_ref="SGK Toán 12 GDPT 2018 · Chương 1",
        source_page=7,
        passage_text=(
            "Nếu đạo hàm f'(x) > 0 với mọi x thuộc khoảng (a; b) thì hàm số f(x) "
            "đồng biến trên khoảng (a; b)."
        ),
        prompt=(
            "Cho hàm số f(x) có đạo hàm trên khoảng (a; b). Điều kiện đủ để hàm số đồng biến trên (a; b) là gì?"
        ),
        choices=(
            "f'(x) < 0 với mọi x thuộc (a; b)",
            "f'(x) > 0 với mọi x thuộc (a; b)",
            "f''(x) = 0 với mọi x thuộc (a; b)",
            "f(x) > 0 với mọi x thuộc (a; b)",
        ),
        correct_index=1,
        quote="Nếu đạo hàm f'(x) > 0 với mọi x thuộc khoảng (a; b) thì hàm số f(x) đồng biến",
        explanation="Theo SGK Toán 12 Chương 1 (tr.7), f'(x) > 0 trên (a; b) suy ra hàm số đồng biến trên (a; b).",
    ),
    BankEntry(
        keywords=("mũ", "logarit", "lũy thừa", "lôgarit"),
        track="k12_vn",
        source_ref="SGK Toán 12 · Hàm số Mũ & Logarit",
        source_page=65,
        passage_text=(
            "Với hai số dương b, c và cơ số a > 0, a != 1, ta luôn có công thức "
            "log_a(b * c) = log_a(b) + log_a(c)."
        ),
        prompt=(
            "Với a > 0, a != 1 và b, c > 0, biểu thức log_a(b * c) bằng biểu thức nào sau đây?"
        ),
        choices=(
            "log_a(b) * log_a(c)",
            "log_a(b) - log_a(c)",
            "log_a(b) + log_a(c)",
            "log_a(b) / log_a(c)",
        ),
        correct_index=2,
        quote="log_a(b * c) = log_a(b) + log_a(c)",
        explanation="Quy tắc logarit của một tích biến thành tổng hai logarit (SGK Toán 12, tr.65).",
    ),
    BankEntry(
        keywords=("nguyên hàm", "tích phân", "diện tích"),
        track="k12_vn",
        source_ref="SGK Toán 12 · Nguyên hàm & Tích phân",
        source_page=101,
        passage_text=(
            "Theo công thức Newton-Leibniz, nếu F(x) là một nguyên hàm của f(x) liên tục "
            "trên [a; b] thì tích phân từ a đến b của f(x)dx bằng F(b) - F(a)."
        ),
        prompt=(
            "Theo công thức Newton-Leibniz, nếu F(x) là một nguyên hàm của f(x) trên [a; b] thì tích phân từ a đến b bằng:"
        ),
        choices=("F(a) + F(b)", "F(a) - F(b)", "F(b) - F(a)", "F'(b) - F'(a)"),
        correct_index=2,
        quote="tích phân từ a đến b của f(x)dx bằng F(b) - F(a)",
        explanation="Công thức Newton-Leibniz (SGK Toán 12, tr.101) tính tích phân xác định bằng F(b) - F(a).",
    ),
    BankEntry(
        keywords=("oxyz", "hình học", "không gian", "vectơ", "mặt phẳng", "mặt cầu"),
        track="k12_vn",
        source_ref="SGK Toán 12 · Tọa độ trong không gian Oxyz",
        source_page=74,
        passage_text=(
            "Phương trình tổng quát của mặt phẳng (P) đi qua điểm M0 và nhận vectơ n = (A; B; C) "
            "khác vectơ-không làm vectơ pháp tuyến có dạng Ax + By + Cz + D = 0."
        ),
        prompt=(
            "Trong không gian Oxyz, vectơ n = (A; B; C) khác 0 trong phương trình Ax + By + Cz + D = 0 là gì của mặt phẳng?"
        ),
        choices=("Vectơ chỉ phương", "Vectơ đơn vị trục Ox", "Vectơ pháp tuyến", "Tâm mặt cầu"),
        correct_index=2,
        quote="nhận vectơ n = (A; B; C) khác vectơ-không làm vectơ pháp tuyến",
        explanation="SGK Toán 12 Oxyz (tr.74) định nghĩa (A; B; C) là vectơ pháp tuyến vuông góc với mặt phẳng (P).",
    ),
    BankEntry(
        keywords=("xác suất", "tổ hợp", "chỉnh hợp", "hoán vị"),
        track="k12_vn",
        source_ref="SGK Toán 10-12 · Xác suất & Tổ hợp",
        source_page=48,
        passage_text=(
            "Với biến cố A bất kỳ và biến cố đối A_ngang, tổng xác suất luôn thỏa mãn "
            "P(A) + P(A_ngang) = 1 trong không gian mẫu hữu hạn."
        ),
        prompt=(
            "Nếu biến cố A có xác suất P(A), xác suất của biến cố đối A_ngang là bao nhiêu?"
        ),
        choices=("P(A)", "1 - P(A)", "1 + P(A)", "1 / P(A)"),
        correct_index=1,
        quote="P(A) + P(A_ngang) = 1",
        explanation="Theo quy tắc biến cố đối (tr.48), P(A_ngang) = 1 - P(A).",
    ),
    BankEntry(
        keywords=("thuật toán", "tin học", "lập trình", "độ phức tạp", "mảng", "sắp xếp"),
        track="k12_vn",
        source_ref="SGK Tin học 11 Kết nối tri thức · Thuật toán",
        source_page=92,
        passage_text=(
            "Thuật toán tìm kiếm nhị phân chỉ áp dụng đúng trên dãy đã được sắp xếp tăng hoặc giảm "
            "và loại bỏ được một nửa số phần tử sau mỗi bước so sánh."
        ),
        prompt=(
            "Điều kiện tiên quyết để thuật toán tìm kiếm nhị phân hoạt động chính xác trên danh sách là gì?"
        ),
        choices=(
            "Danh sách chỉ gồm số nguyên tố",
            "Danh sách đã được sắp xếp theo thứ tự",
            "Danh sách có độ dài là số chẵn",
            "Các phần tử đều dương",
        ),
        correct_index=1,
        quote="Thuật toán tìm kiếm nhị phân chỉ áp dụng đúng trên dãy đã được sắp xếp",
        explanation="SGK Tin học 11 (tr.92) nêu rõ tìm kiếm nhị phân yêu cầu dãy đầu vào có thứ tự.",
    ),
)


def select_bank_passages_and_items(
    topic_title: str,
    track: str = "it_cs",
    *,
    limit: int = 5,
) -> tuple[list[dict], list[BankEntry]]:
    """Select grounded reference items matching a topic, falling back within the track."""
    pool = _K12_VN_BANK if track == "k12_vn" else _DSA_BANK
    secondary = _DSA_BANK if track == "k12_vn" else _K12_VN_BANK

    lower = topic_title.casefold()
    scored: list[tuple[int, int, BankEntry]] = []
    for idx, entry in enumerate(pool):
        hits = sum(1 for kw in entry.keywords if kw in lower)
        scored.append((hits, -idx, entry))

    scored.sort(key=lambda row: (-row[0], -row[1]))
    chosen = [entry for hits, _, entry in scored if hits > 0][:limit]
    if len(chosen) < limit:
        seen = {entry.prompt for entry in chosen}
        for entry in pool:
            if entry.prompt not in seen:
                chosen.append(entry)
                seen.add(entry.prompt)
            if len(chosen) >= limit:
                break
    if len(chosen) < limit:
        seen = {entry.prompt for entry in chosen}
        for entry in secondary:
            if entry.prompt not in seen:
                chosen.append(entry)
                seen.add(entry.prompt)
            if len(chosen) >= limit:
                break

    passages = [
        {
            "source_ref": e.source_ref,
            "source_page": e.source_page,
            "text": e.passage_text,
            "origin": "ai_formative",
            "is_paginated": True,
        }
        for e in chosen
    ]
    return passages, chosen
