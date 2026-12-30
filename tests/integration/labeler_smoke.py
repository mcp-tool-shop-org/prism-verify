"""Run after building the real labeler image on Linux CI."""

from prism.eval.container_sandbox import label_candidate, signature_candidate
from prism.eval.familygen import ProblemSpec

problem = ProblemSpec(
    id="labeler-smoke", intent="sum", entry_point="total", libs=("numpy",),
    test_code="""
def check(candidate):
    assert candidate([1, 2]) == 3

def failing_tests(candidate):
    return [] if candidate([1, 2]) == 3 else ["sum"]
""",
)
code = """
import os
import numpy
assert os.getuid() == 10001
def total(values):
    return numpy.sum(values)
"""
result = label_candidate(code, problem)
assert result.passed, result
assert signature_candidate(code, problem) == frozenset()
assert signature_candidate("def total(values): return 0", problem) == {"sum"}
print("UID 10001: NumPy label passed, clean and failing signatures matched")
