"""Dependency-graph utilities (pure functions)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def find_cycle(edges: Mapping[str, Iterable[str]]) -> list[str] | None:
    """Return one cycle as ``[a, b, ..., a]`` if the graph ``node -> depends_on`` has one."""
    white, grey, black = 0, 1, 2
    color: dict[str, int] = {}
    parent: dict[str, str] = {}
    graph = {node: list(deps) for node, deps in edges.items()}

    for start in graph:
        if color.get(start, white) != white:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        color[start] = grey
        while stack:
            node, index = stack[-1]
            deps = graph.get(node, [])
            if index < len(deps):
                stack[-1] = (node, index + 1)
                nxt = deps[index]
                state = color.get(nxt, white)
                if state == white:
                    color[nxt] = grey
                    parent[nxt] = node
                    stack.append((nxt, 0))
                elif state == grey:
                    cycle = [nxt]
                    cur = node
                    while cur != nxt:
                        cycle.append(cur)
                        cur = parent[cur]
                    cycle.append(nxt)
                    cycle.reverse()
                    return cycle
            else:
                color[node] = black
                stack.pop()
    return None


def topological_order(edges: Mapping[str, Iterable[str]]) -> list[str]:
    """Dependencies first. Ties keep input order. Raises ValueError on a cycle."""
    cycle = find_cycle(edges)
    if cycle:
        raise ValueError(f"dependency cycle: {' -> '.join(cycle)}")
    graph = {node: list(deps) for node, deps in edges.items()}
    done: set[str] = set()
    order: list[str] = []

    def visit(node: str) -> None:
        if node in done:
            return
        for dep in graph.get(node, []):
            visit(dep)
        done.add(node)
        order.append(node)

    for node in graph:
        visit(node)
    return order
