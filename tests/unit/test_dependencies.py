import itertools

import pytest

from sads.orchestrator.dependencies import find_cycle, topological_order


def test_no_cycle() -> None:
    assert find_cycle({"a": [], "b": ["a"], "c": ["a", "b"]}) is None


@pytest.mark.parametrize(
    "edges",
    [
        {"a": ["a"]},
        {"a": ["b"], "b": ["a"]},
        {"a": ["b"], "b": ["c"], "c": ["a"], "d": []},
        {"x": [], "a": ["x", "b"], "b": ["c"], "c": ["a"]},
    ],
)
def test_cycle_found_and_closed(edges: dict[str, list[str]]) -> None:
    cycle = find_cycle(edges)
    assert cycle is not None
    assert cycle[0] == cycle[-1]
    for node, nxt in itertools.pairwise(cycle):
        assert nxt in edges[node]


def test_topological_order_dependencies_first() -> None:
    order = topological_order({"deploy": ["test"], "test": ["build"], "build": [], "docs": []})
    assert order.index("build") < order.index("test") < order.index("deploy")
    assert set(order) == {"deploy", "test", "build", "docs"}


def test_topological_order_rejects_cycle() -> None:
    with pytest.raises(ValueError, match="cycle"):
        topological_order({"a": ["b"], "b": ["a"]})


def test_deep_chain_has_no_recursion_problem_in_cycle_detection() -> None:
    edges = {f"n{i}": [f"n{i + 1}"] for i in range(5000)}
    edges["n5000"] = []
    assert find_cycle(edges) is None
