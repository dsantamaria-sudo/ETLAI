"""Generalize graph: synthesize ONE solution.py that works on all of a skill's test files.

    collect ──no solutions──► END
      │  (each test file solved by pipeline's step graph, sequentially)
      ▼
    synthesize ─► validate ──all pass──► save ─► END
      ▲              │
      └──fail, iterations left──┘   fail, no iterations left ──► END

Input: {"skill_path": "skills/detect_headers", "max_iterations": 5, "max_attempts": 10}
"""
from langgraph.graph import END, START, StateGraph

from generalize_graph.utils.nodes import (
    collect,
    route_after_collect,
    route_after_validate,
    save,
    synthesize,
    validate,
)
from generalize_graph.utils.state import GeneralizeState


def build_graph() -> StateGraph:
    g = StateGraph(GeneralizeState)
    g.add_node("collect", collect)
    g.add_node("synthesize", synthesize)
    g.add_node("validate", validate)
    g.add_node("save", save)

    g.add_edge(START, "collect")
    g.add_conditional_edges("collect", route_after_collect, {"synthesize": "synthesize", "end": END})
    g.add_edge("synthesize", "validate")
    g.add_conditional_edges("validate", route_after_validate, {"save": "save", "synthesize": "synthesize", "end": END})
    g.add_edge("save", END)
    return g


graph = build_graph().compile()
