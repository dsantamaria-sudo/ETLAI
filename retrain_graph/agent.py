"""Retrain graph: rewrite solution.py from real-world failures, validate it, ask for approval, save.

    load ──no failures──► END
      │
      ▼
    propose ─► validate ──all pass──► review (interrupt) ──approved──► save ─► END
      ▲            │                        └──rejected──► END
      └─fail, iterations left─┘  fail, no iterations left ─► END

Input: {"skill_path": "skills/detect_headers", "max_iterations": 5, "auto_approve": false, "clear_after": false}
"""
from langgraph.graph import END, START, StateGraph

from retrain_graph.utils.nodes import (
    load,
    propose,
    review,
    route_after_load,
    route_after_review,
    route_after_validate,
    save,
    validate,
)
from retrain_graph.utils.state import RetrainState


def build_graph() -> StateGraph:
    g = StateGraph(RetrainState)
    g.add_node("load", load)
    g.add_node("propose", propose)
    g.add_node("validate", validate)
    g.add_node("review", review)
    g.add_node("save", save)

    g.add_edge(START, "load")
    g.add_conditional_edges("load", route_after_load, {"propose": "propose", "end": END})
    g.add_edge("propose", "validate")
    g.add_conditional_edges("validate", route_after_validate, {"review": "review", "propose": "propose", "end": END})
    g.add_conditional_edges("review", route_after_review, {"save": "save", "end": END})
    g.add_edge("save", END)
    return g


# Compiled without a checkpointer: the LangGraph server supplies persistence.
# CLIs compile build_graph() with their own checkpointer to support interrupt().
graph = build_graph().compile()
