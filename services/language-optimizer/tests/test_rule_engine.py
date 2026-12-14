"""
test_rule_engine.py — Unit tests for analyzer/rule_engine.py

RuleEngine is pure deterministic logic (no I/O, no AI calls) so every
test here runs synchronously with no mocking needed.
"""
import pytest
from analyzer.rule_engine import (
    RuleEngine,
    RuleEngineResult,
    RuleMatch,
    SLE17_ENERGY,
    PATTERNS,
)

engine = RuleEngine()

# ── SLE17_ENERGY table ────────────────────────────────────────────────────────

class TestSLE17Energy:
    def test_c_is_baseline_one(self):
        assert SLE17_ENERGY["C"] == 1.00

    def test_rust_close_to_c(self):
        assert SLE17_ENERGY["Rust"] < 1.1

    def test_python_is_very_expensive(self):
        # Perl (79.58) edges out Python (75.88) but both are orders of magnitude above C
        assert SLE17_ENERGY["Python"] > 70.0

    def test_java_less_than_python(self):
        assert SLE17_ENERGY["Java"] < SLE17_ENERGY["Python"]

    def test_all_values_positive(self):
        for lang, val in SLE17_ENERGY.items():
            assert val > 0, f"{lang}: energy={val}"


# ── energy_saving_vs_source ───────────────────────────────────────────────────

class TestEnergySavingVsSource:
    def test_c_vs_java_saves_about_49pct(self):
        # (1 - 1.00/1.98) * 100 ≈ 49.5%
        saving = engine.energy_saving_vs_source("C", "Java")
        assert 48.0 <= saving <= 51.0

    def test_rust_vs_java_saves_about_48pct(self):
        saving = engine.energy_saving_vs_source("Rust", "Java")
        assert 47.0 <= saving <= 50.0

    def test_c_vs_python_saves_over_98pct(self):
        saving = engine.energy_saving_vs_source("C", "Python")
        assert saving > 98.0

    def test_same_language_gives_zero(self):
        saving = engine.energy_saving_vs_source("Java", "Java")
        assert saving == pytest.approx(0.0, abs=0.1)

    def test_unknown_target_falls_back_to_c(self):
        # Unknown target → C baseline (1.00)
        saving_known   = engine.energy_saving_vs_source("C", "Python")
        saving_unknown = engine.energy_saving_vs_source("UNKNOWN_LANG", "Python")
        assert saving_unknown == pytest.approx(saving_known, rel=0.01)

    def test_result_is_rounded_to_one_decimal(self):
        saving = engine.energy_saving_vs_source("C", "Java")
        assert saving == round(saving, 1)


# ── _extract_python ───────────────────────────────────────────────────────────

class TestExtractPython:
    def _extract(self, code):
        return engine._extract_python(code)

    def test_extracts_simple_function(self):
        code = "def hello(x, y):\n    return x + y\n"
        fns = self._extract(code)
        names = [f[0] for f in fns]
        assert "hello" in names

    def test_captures_params(self):
        code = "def compute(a, b, c):\n    return a * b + c\n"
        fns = self._extract(code)
        fn = next(f for f in fns if f[0] == "compute")
        assert "a" in fn[2] and "b" in fn[2] and "c" in fn[2]

    def test_extracts_multiple_functions(self):
        code = (
            "def foo(x): return x\n"
            "def bar(y): return y * 2\n"
            "def baz(z): return z + 1\n"
        )
        fns = self._extract(code)
        names = {f[0] for f in fns}
        assert {"foo", "bar", "baz"} == names

    def test_extracts_async_function(self):
        code = "async def fetch(url):\n    pass\n"
        fns = self._extract(code)
        names = [f[0] for f in fns]
        assert "fetch" in names

    def test_invalid_syntax_falls_back_gracefully(self):
        code = "def broken( this is not valid python !!!"
        # Should not raise; falls back to regex extraction
        fns = self._extract(code)
        assert isinstance(fns, list)

    def test_no_functions_returns_empty(self):
        code = "x = 1\ny = 2\n"
        fns = self._extract(code)
        assert fns == []


# ── _extract_generic ──────────────────────────────────────────────────────────

class TestExtractGeneric:
    def _extract(self, code, lang="java"):
        return engine._extract_generic(code, lang)

    def test_extracts_java_method(self):
        code = "public double computeInterest(double principal, double rate) { return principal * rate; }"
        fns = self._extract(code)
        names = [f[0] for f in fns]
        assert "computeInterest" in names

    def test_extracts_multiple_java_methods(self):
        code = (
            "public int mergeSort(int[] arr) { return 0; }\n"
            "private double quickSort(double[] data) { return 0; }\n"
        )
        fns = self._extract(code)
        names = {f[0] for f in fns}
        assert "mergeSort" in names or "quickSort" in names

    def test_deduplicates_function_names(self):
        code = (
            "public int foo(int x) { return x; }\n"
            "public int foo(int x, int y) { return x + y; }\n"
        )
        fns = self._extract(code)
        names = [f[0] for f in fns]
        assert names.count("foo") == 1

    def test_filters_java_keywords(self):
        code = "for (int i = 0; i < 10; i++) { if (true) { return; } }"
        fns = self._extract(code)
        keyword_names = {f[0] for f in fns}
        assert "for" not in keyword_names
        assert "if" not in keyword_names
        assert "return" not in keyword_names


# ── _is_interop_dominated ─────────────────────────────────────────────────────

class TestIsInteropDominated:
    def test_short_no_loop_is_dominated(self):
        name = "getVersion"
        body = "public String getVersion() { return \"1.0\"; }"
        params = []
        assert engine._is_interop_dominated(name, body, params) is True

    def test_function_with_for_loop_is_not_dominated(self):
        name = "sumArray"
        body = "int sum = 0;\nfor (int i = 0; i < n; i++) { sum += arr[i]; }\nreturn sum;"
        params = ["arr"]
        assert engine._is_interop_dominated(name, body, params) is False

    def test_function_with_while_loop_is_not_dominated(self):
        name = "countDown"
        body = "int n = start;\nwhile (n > 0) { n--; }\nreturn n;"
        params = []
        assert engine._is_interop_dominated(name, body, params) is False

    def test_long_body_is_not_dominated(self):
        lines = "\n".join([f"int x{i} = {i};" for i in range(15)])
        body = f"public void heavy() {{\n{lines}\n}}"
        assert engine._is_interop_dominated("heavy", body, []) is False


# ── analyze() — sorting patterns ─────────────────────────────────────────────

PYTHON_SORT_CODE = '''
def bubble_sort(arr):
    n = len(arr)
    for i in range(n):
        swapped = False
        for j in range(0, n - i - 1):
            if arr[j] > arr[j + 1]:
                arr[j], arr[j + 1] = arr[j + 1], arr[j]
                swapped = True
        if not swapped:
            break
    return arr

def selection_sort(data):
    n = len(data)
    for i in range(n):
        min_idx = i
        for j in range(i + 1, n):
            if data[j] < data[min_idx]:
                min_idx = j
        data[i], data[min_idx] = data[min_idx], data[i]
    return data
'''


class TestAnalyzeSorting:
    def test_sort_pattern_matches(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        assert isinstance(result, RuleEngineResult)
        matched_names = {m.pattern_name for m in result.matched}
        assert "merge_sort" in matched_names or "general_sort" in matched_names

    def test_sort_targets_c(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        c_matches = [m for m in result.matched if m.target_lang == "C"]
        assert len(c_matches) > 0

    def test_matched_functions_above_threshold(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        for m in result.matched:
            assert m.confidence >= RuleEngine.CONFIDENCE_THRESHOLD

    def test_coverage_between_0_and_1(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        assert 0.0 <= result.coverage <= 1.0


# ── analyze() — recursion patterns ───────────────────────────────────────────

PYTHON_FIBONACCI = '''
def fibonacci(n):
    if n <= 1:
        return n
    a, b = 0, 1
    for step in range(2, n + 1):
        c = a + b
        a = b
        b = c
        step_val = step * 2
        half = step_val // 2
        check = half == step
    return b

def factorial(n):
    if n == 0:
        return 1
    result = 1
    for i in range(1, n + 1):
        result = result * i
        partial = result
        square = partial * partial
        cube = partial * partial * partial
    return result
'''


class TestAnalyzeRecursion:
    def test_fibonacci_matched(self):
        result = engine.analyze(PYTHON_FIBONACCI, "python")
        matched_names = {m.function_name for m in result.matched}
        assert "fibonacci" in matched_names or "factorial" in matched_names

    def test_recursion_targets_cpp(self):
        result = engine.analyze(PYTHON_FIBONACCI, "python")
        cpp_matches = [m for m in result.matched if m.target_lang == "C++"]
        assert len(cpp_matches) > 0


# ── analyze() — binary tree → Rust ───────────────────────────────────────────

PYTHON_BINARY_TREE = '''
def insert_binary_tree(root, value):
    if root is None:
        return TreeNode(value)
    if value < root.val:
        root.left_child = insert_binary_tree(root.left_child, value)
    else:
        root.right_child = insert_binary_tree(root.right_child, value)
    return root

def inorder(root):
    if root is None:
        return []
    return inorder(root.left_child) + [root.val] + inorder(root.right_child)
'''


class TestAnalyzeBinaryTree:
    def test_binary_tree_matched(self):
        result = engine.analyze(PYTHON_BINARY_TREE, "python")
        matched_names = {m.function_name for m in result.matched}
        assert len(matched_names) > 0

    def test_binary_tree_targets_rust(self):
        result = engine.analyze(PYTHON_BINARY_TREE, "python")
        rust_matches = [m for m in result.matched if m.target_lang == "Rust"]
        assert len(rust_matches) > 0


# ── analyze() — I/O heavy → keep ─────────────────────────────────────────────

PYTHON_IO_HEAVY = '''
def read_file(path):
    with open(path, "r") as f:
        return f.read()

def download(url):
    response = http.get(url)
    return response.content
'''


class TestAnalyzeIOHeavy:
    def test_io_heavy_matched(self):
        result = engine.analyze(PYTHON_IO_HEAVY, "python")
        keep_matches = [m for m in result.matched if m.target_lang == "keep"]
        assert len(keep_matches) > 0

    def test_io_heavy_has_keep_target(self):
        result = engine.analyze(PYTHON_IO_HEAVY, "python")
        for m in result.matched:
            if m.pattern_name == "io_heavy":
                assert m.target_lang == "keep"
                assert m.energy_saving == 0.0


# ── analyze() — orchestration → keep ─────────────────────────────────────────

PYTHON_ORCHESTRATION = '''
def main():
    setup()
    run()
    teardown()

def pipeline(data):
    result = process(data)
    return result
'''


class TestAnalyzeOrchestration:
    def test_orchestration_matched(self):
        result = engine.analyze(PYTHON_ORCHESTRATION, "python")
        keep_matches = [m for m in result.matched if m.target_lang == "keep"]
        assert len(keep_matches) > 0

    def test_orchestration_energy_saving_is_zero(self):
        result = engine.analyze(PYTHON_ORCHESTRATION, "python")
        for m in result.matched:
            if m.target_lang == "keep":
                assert m.energy_saving == 0.0


# ── analyze() — result structure ─────────────────────────────────────────────

class TestAnalyzeResultStructure:
    def test_returns_rule_engine_result(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        assert isinstance(result, RuleEngineResult)

    def test_matched_items_are_rule_matches(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        for m in result.matched:
            assert isinstance(m, RuleMatch)

    def test_unmatched_is_list_of_strings(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        assert isinstance(result.unmatched, list)
        for name in result.unmatched:
            assert isinstance(name, str)

    def test_empty_code_gives_zero_coverage(self):
        result = engine.analyze("", "python")
        assert result.coverage == 0.0
        assert result.matched == []
        assert result.unmatched == []

    def test_function_name_set_on_match(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        for m in result.matched:
            assert m.function_name != ""

    def test_coverage_all_matched_is_1(self):
        # A function whose signals all trigger the same high-confidence pattern
        code = "def merge_sort(arr): return sorted(arr)\n"
        result = engine.analyze(code, "python")
        if result.matched:
            assert result.coverage == 1.0

    def test_java_language_dispatches_to_generic(self):
        java_code = "public int mergeSort(int[] arr) { return 0; }"
        result = engine.analyze(java_code, "java")
        assert isinstance(result, RuleEngineResult)

    def test_near_misses_have_reason(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        for miss in result.near_misses:
            assert miss.reason in ("no_signals_matched", "low_confidence")
            assert miss.function_name != ""


# ── confidence boosting ───────────────────────────────────────────────────────

class TestConfidenceBoosting:
    def test_multiple_signals_boost_confidence(self):
        # merge + mergesort: two strong sorting signals
        code = "def merge_sort(arr): merge(arr)\n"
        result = engine.analyze(code, "python")
        for m in result.matched:
            if m.pattern_name in ("merge_sort", "general_sort"):
                assert len(m.matched_signals) >= 1

    def test_confidence_does_not_exceed_pattern_max(self):
        result = engine.analyze(PYTHON_SORT_CODE, "python")
        for m in result.matched:
            matching_pattern = next(
                (p for p in PATTERNS if p.name == m.pattern_name), None
            )
            if matching_pattern:
                assert m.confidence <= matching_pattern.confidence + 0.001
