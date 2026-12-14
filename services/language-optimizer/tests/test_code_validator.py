"""
test_code_validator.py — Tests for analyzer/code_validator.py

Pure string transforms (_fix_common_rust_issues, _fix_common_c_issues,
_strip_fences) need no mocking. validate_and_fix is tested with a mocked
_compile so no compiler needs to be present.
"""
import pytest
from unittest.mock import patch, MagicMock

from analyzer.code_validator import (
    _fix_common_rust_issues,
    _fix_common_c_issues,
    _strip_fences,
    validate_and_fix,
    ValidationResult,
    MAX_RETRIES,
)


# ── _strip_fences ─────────────────────────────────────────────────────────────

class TestStripFences:
    def test_strips_triple_backtick(self):
        text = "```\nint main() { return 0; }\n```"
        assert _strip_fences(text) == "int main() { return 0; }"

    def test_strips_language_tagged_fence(self):
        text = "```c\nint main() { return 0; }\n```"
        assert _strip_fences(text) == "int main() { return 0; }"

    def test_strips_rust_fence(self):
        text = "```rust\nfn main() {}\n```"
        assert _strip_fences(text) == "fn main() {}"

    def test_strips_cpp_fence(self):
        text = "```c++\n#include <cstdio>\n```"
        assert _strip_fences(text) == "#include <cstdio>"

    def test_no_fence_is_unchanged(self):
        code = "int x = 42;"
        assert _strip_fences(code) == code

    def test_strips_whitespace_around_code(self):
        text = "  \n```\ncode here\n```\n  "
        assert _strip_fences(text) == "code here"

    def test_empty_string_returns_empty(self):
        assert _strip_fences("") == ""

    def test_multiline_code_preserved(self):
        inner = "#include <stdio.h>\nvoid foo() {\n    printf(\"hi\");\n}"
        text = f"```c\n{inner}\n```"
        result = _strip_fences(text)
        assert "#include <stdio.h>" in result
        assert "printf" in result


# ── _fix_common_c_issues ──────────────────────────────────────────────────────

class TestFixCommonCIssues:
    def test_adds_stdlib_for_malloc(self):
        code = "void* buf = malloc(100);"
        result = _fix_common_c_issues(code)
        assert "#include <stdlib.h>" in result

    def test_adds_stdlib_for_free(self):
        code = "free(ptr);"
        result = _fix_common_c_issues(code)
        assert "#include <stdlib.h>" in result

    def test_adds_math_for_sqrt(self):
        code = "double x = sqrt(4.0);"
        result = _fix_common_c_issues(code)
        assert "#include <math.h>" in result

    def test_adds_math_for_log(self):
        code = "double v = log(x);"
        result = _fix_common_c_issues(code)
        assert "#include <math.h>" in result

    def test_adds_string_for_strcmp(self):
        code = "int eq = strcmp(a, b);"
        result = _fix_common_c_issues(code)
        assert "#include <string.h>" in result

    def test_adds_stdio_for_printf(self):
        code = "printf(\"hello\");"
        result = _fix_common_c_issues(code)
        assert "#include <stdio.h>" in result

    def test_adds_stdint_for_uint64(self):
        code = "uint64_t counter = 0;"
        result = _fix_common_c_issues(code)
        assert "#include <stdint.h>" in result

    def test_does_not_duplicate_existing_include(self):
        code = "#include <stdlib.h>\nvoid* p = malloc(10);"
        result = _fix_common_c_issues(code)
        assert result.count("#include <stdlib.h>") == 1

    def test_fixes_box_muller_volatility_pattern(self):
        code = "double mag = volatility * sqrt(-2.0 * log(u));"
        result = _fix_common_c_issues(code)
        assert "double mag = sqrt(-2.0 * log(u));" in result
        assert "volatility *" not in result

    def test_fixes_box_muller_float_variant(self):
        code = "double mag = volatility * sqrt(-2.0f * logf(u));"
        result = _fix_common_c_issues(code)
        assert "double mag = sqrt(-2.0f * logf(u));" in result

    def test_code_without_known_symbols_unchanged(self):
        code = "int add(int a, int b) { return a + b; }"
        result = _fix_common_c_issues(code)
        assert result == code


# ── _fix_common_rust_issues ───────────────────────────────────────────────────

class TestFixCommonRustIssues:
    def test_adds_allow_attribute_if_missing(self):
        code = "pub fn hello() {}"
        result = _fix_common_rust_issues(code)
        assert "#![allow" in result

    def test_does_not_duplicate_allow_attribute(self):
        code = "#![allow(non_snake_case, dead_code)]\npub fn hello() {}"
        result = _fix_common_rust_issues(code)
        assert result.count("#![allow") == 1

    def test_fixes_to_string_lossy_lowercase(self):
        code = "let s = path.to_string_lossy().to_lowercase();"
        result = _fix_common_rust_issues(code)
        assert ".to_lowercase().to_string()" in result

    def test_does_not_double_to_string(self):
        # Applying the fix twice should not produce triple .to_string()
        code = "let s = path.to_string_lossy().to_lowercase();"
        once  = _fix_common_rust_issues(code)
        twice = _fix_common_rust_issues(once)
        assert ".to_string().to_string()" not in twice

    def test_fixes_into_owned_on_to_lowercase(self):
        code = "let s = x.to_lowercase().into_owned();"
        result = _fix_common_rust_issues(code)
        assert ".into_owned()" not in result
        assert ".to_string()" in result

    def test_fixes_to_string_lossy_into_owned(self):
        code = "let s = p.to_string_lossy().into_owned();"
        result = _fix_common_rust_issues(code)
        assert ".into_owned()" not in result

    def test_removes_unused_cstring_import(self):
        code = "use std::ffi::{CStr, CString};\nfn f(s: *const i8) {}"
        # CString not used in body → strip to CStr only
        result = _fix_common_rust_issues(code)
        assert "CString" not in result or "use std::ffi::{CStr, CString}" not in result

    def test_adds_cstring_import_if_used_but_missing(self):
        code = "use std::ffi::CStr;\nlet cs = CString::new(\"hi\").unwrap();"
        result = _fix_common_rust_issues(code)
        assert "CString" in result and "use std::ffi" in result

    def test_fixes_c_int_c_char_import(self):
        code = "use std::os::raw::{c_char, c_int};\nfn f(x: c_char) {}"
        result = _fix_common_rust_issues(code)
        assert "c_int" not in result.split("use std::os::raw")[1].split(";")[0]


# ── validate_and_fix ─────────────────────────────────────────────────────────

class TestValidateAndFix:
    _MOCK_SUCCESS = (True, "", "/tmp/func.bc")
    _MOCK_FAIL    = (False, "error: undeclared identifier 'x'", "")

    def test_c_success_on_first_attempt(self):
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_SUCCESS):
            r = validate_and_fix("int foo() { return 0; }", "C", "foo", None)
        assert r.success is True
        assert r.attempts == 1

    def test_rust_success_on_first_attempt(self):
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_SUCCESS):
            r = validate_and_fix("pub fn bar() {}", "Rust", "bar", None)
        assert r.success is True

    def test_cpp_success_on_first_attempt(self):
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_SUCCESS):
            r = validate_and_fix("#include <cstdio>\nvoid baz() {}", "C++", "baz", None)
        assert r.success is True

    def test_unsupported_lang_returns_success_with_zero_attempts(self):
        r = validate_and_fix("print('hi')", "Python", "script", None)
        assert r.success is True
        assert r.attempts == 0

    def test_all_attempts_fail_returns_failure(self):
        api_caller = MagicMock(return_value="int foo() { }")
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_FAIL):
            r = validate_and_fix("int foo() { BROKEN }", "C", "foo", api_caller)
        assert r.success is False
        assert r.attempts == MAX_RETRIES

    def test_calls_api_caller_on_failure(self):
        api_caller = MagicMock(return_value="int foo() { return 0; }")
        compile_responses = [self._MOCK_FAIL, self._MOCK_SUCCESS]
        with patch("analyzer.code_validator._compile", side_effect=compile_responses):
            r = validate_and_fix("BROKEN", "C", "foo", api_caller)
        api_caller.assert_called_once()
        assert r.success is True

    def test_api_caller_exception_stops_retries(self):
        api_caller = MagicMock(side_effect=RuntimeError("network error"))
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_FAIL):
            r = validate_and_fix("BROKEN", "C", "foo", api_caller)
        assert r.success is False

    def test_validation_result_has_bitcode_path_on_success(self):
        with patch("analyzer.code_validator._compile", return_value=self._MOCK_SUCCESS):
            r = validate_and_fix("int foo() { return 0; }", "C", "foo", None)
        assert r.bitcode_path == "/tmp/func.bc"

    def test_c_code_gets_common_fixes_applied(self):
        # _fix_common_c_issues is called before _compile for C
        code = "double v = sqrt(4.0);"
        captured = []

        def _capture_compile(code, *args, **kwargs):
            captured.append(code)
            return self._MOCK_SUCCESS

        with patch("analyzer.code_validator._compile", side_effect=_capture_compile):
            validate_and_fix(code, "C", "compute", None)

        assert captured, "compile was never called"
        assert "#include <math.h>" in captured[0]

    def test_rust_code_gets_allow_attribute(self):
        code = "pub fn hello() {}"
        captured = []

        def _capture_compile(code, *args, **kwargs):
            captured.append(code)
            return self._MOCK_SUCCESS

        with patch("analyzer.code_validator._compile", side_effect=_capture_compile):
            validate_and_fix(code, "Rust", "hello", None)

        assert "#![allow" in captured[0]
