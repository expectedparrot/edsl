"""Definition reuse remains bounded under mixed sizes and concurrent misses."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest

from edsl.workflows._definition_cache import definition_cache


def test_byte_budget_evicts_least_recently_used_definitions():
    calls = []

    @definition_cache(maxsize=8, maxbytes=5)
    def compile_definition(value):
        calls.append(value)
        return {"value": value}

    first = compile_definition("aa")
    compile_definition("bb")
    assert compile_definition("aa") is first
    compile_definition("ccc")
    assert compile_definition.cache_info().currbytes == 5
    assert compile_definition("aa") is first
    compile_definition("bb")
    assert calls == ["aa", "bb", "ccc", "bb"]
    assert compile_definition.cache_info().currbytes == 4


def test_utf8_size_and_multiple_key_parts_count_towards_the_budget():
    @definition_cache(maxsize=8, maxbytes=5)
    def compile_definition(*parts):
        return list(parts)

    first = compile_definition("é", "猫")
    assert compile_definition.cache_info().currbytes == 5
    assert compile_definition("é", "猫") is first
    assert compile_definition("é", "猫", "x") == ["é", "猫", "x"]
    assert compile_definition.cache_info().currbytes == 5
    assert compile_definition("é", "猫") is first


def test_entry_budget_and_failed_compilation():
    calls = []

    @definition_cache(maxsize=2, maxbytes=100)
    def compile_definition(value):
        calls.append(value)
        if value == "invalid":
            raise ValueError("Invalid definition")
        return value

    for value in ("a", "b", "c"):
        compile_definition(value)
    assert compile_definition.cache_info().currsize == 2
    for _ in range(2):
        with pytest.raises(ValueError, match="Invalid definition"):
            compile_definition("invalid")
    assert calls.count("invalid") == 2
    assert compile_definition.cache_info().currsize == 2


def test_concurrent_compilations_keep_correct_values_and_both_bounds():
    @definition_cache(maxsize=3, maxbytes=9)
    def compile_definition(value):
        return {"source": value}

    values = [str(number) * 3 for number in range(8)] * 8
    with ThreadPoolExecutor(max_workers=8) as pool:
        result = list(pool.map(compile_definition, values))
    assert [item["source"] for item in result] == values
    assert compile_definition.cache_info().currbytes <= 9
    assert compile_definition.cache_info().currsize <= 3


def test_clear_during_compilation_does_not_retain_the_old_result():
    started, finish = Event(), Event()

    @definition_cache(maxsize=8, maxbytes=10)
    def compile_definition(value):
        started.set()
        assert finish.wait(5)
        return value

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(compile_definition, "one")
        try:
            assert started.wait(5)
            compile_definition.cache_clear()
        finally:
            finish.set()
        assert future.result(timeout=5) == "one"
    assert compile_definition.cache_info().currsize == 0
    assert compile_definition.cache_info().currbytes == 0


def test_simultaneous_misses_for_one_definition_retain_and_count_it_once():
    compiling = Barrier(4)

    @definition_cache(maxsize=8, maxbytes=10)
    def compile_definition(value):
        compiling.wait(timeout=5)
        return {"source": value}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(compile_definition, ["same"] * 4))
    assert all(result is results[0] for result in results)
    assert results[0] == {"source": "same"}
    assert compile_definition.cache_info().currsize == 1
    assert compile_definition.cache_info().currbytes == 4
    assert compile_definition.cache_info().misses == 4
    assert compile_definition("same") is results[0]
