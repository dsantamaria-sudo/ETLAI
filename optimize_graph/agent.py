"""Optimize graph: evaluate a skill on its test files and iteratively rewrite its ## Instructions.

    evaluate ──score ≥ target──► END
      ▲  │
      │  ▼
      │ propose ──no changes──► END
      │  │
      │  ▼
      │ review (interrupt) ──rejected──► END
      │  │ approved
      │  ▼
      └─ apply ──max iterations──► END

Input: {"skill_path": "skills/detect_headers", "max_iterations": 10, "target_score": 1.0}
"""
from langgraph.graph import END, START, StateGraph

from optimize_graph.utils.nodes import (
    apply,
    evaluate,
    propose,
    review,
    route_after_apply,
    route_after_evaluate,
    route_after_propose,
    route_after_review,
)
from optimize_graph.utils.state import OptimizeState


def build_graph() -> StateGraph:
    g = StateGraph(OptimizeState)
    g.add_node("evaluate", evaluate)
    g.add_node("propose", propose)
    g.add_node("review", review)
    g.add_node("apply", apply)

    g.add_edge(START, "evaluate")
    g.add_conditional_edges("evaluate", route_after_evaluate, {"propose": "propose", "end": END})
    g.add_conditional_edges("propose", route_after_propose, {"review": "review", "end": END})
    g.add_conditional_edges("review", route_after_review, {"apply": "apply", "end": END})
    g.add_conditional_edges("apply", route_after_apply, {"evaluate": "evaluate", "end": END})
    return g


# Compiled without a checkpointer: the LangGraph server supplies persistence.
# CLIs compile build_graph() with their own checkpointer to support interrupt().
graph = build_graph().compile()
