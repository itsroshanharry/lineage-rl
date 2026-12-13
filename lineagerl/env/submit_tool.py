"""The `submit(verdict, root_cause_model, root_cause_columns)` tool (CLAUDE.md, Phase 2).

verifiers launches a Toolset as its own process (`python -m <its module>`), beside the agent on the
evaluator, never in the agent's sandbox. It records the verdict in the rollout state that the task
hooks share (`trace.state`); LineageTask.finalize reads it from there.
"""

import json

import verifiers.v1 as vf


class LineageState(vf.State):
    """Rollout state shared by the task hooks and the `submit` tool server."""

    model_names: list[str] = []
    """Models in the agent's project, so the tool can reject a name that does not exist."""
    submission: dict | None = None
    """The last valid `submit` call; None until the agent makes one."""
    submit_calls: int = 0


def check_submit(verdict: str, root_cause_model: str, root_cause_columns: list[str] | None,
                 model_names: list[str]) -> tuple[dict | None, str]:
    """The tool's rules, shared with the local runner (lineagerl/train/local_agent.py): the
    submission to record (None if rejected) and the message the agent sees."""
    cols = [c.strip() for c in (root_cause_columns or []) if isinstance(c, str) and c.strip()]
    if verdict == "fault":
        if not root_cause_model:
            return None, "error: verdict \"fault\" needs root_cause_model (the model where the bug is) and root_cause_columns"
        if model_names and root_cause_model not in model_names:
            return None, f"error: no model named {root_cause_model!r} under models/"
    elif verdict == "no_fault":
        if root_cause_model or cols:
            return None, "error: verdict \"no_fault\" takes no root_cause_model or root_cause_columns"
    else:
        return None, "error: verdict must be \"fault\" or \"no_fault\""
    sub = {"verdict": verdict, "root_cause_model": root_cause_model if verdict == "fault" else None,
           "root_cause_columns": cols[:200]}
    return sub, ("submitted: " + json.dumps(sub) + "\nYour edited models/*.sql files are collected from "
                 "disk when you finish. You may submit again to change the verdict; the last submission counts.")


class SubmitToolset(vf.Toolset[vf.ToolsetConfig, LineageState]):
    """The `submit(verdict, root_cause_model, root_cause_columns)` tool of the CLAUDE.md spec. It runs
    beside the agent (on the evaluator), not in the agent's sandbox, and only records the verdict:
    the edited models/*.sql files are still collected from the workspace at finalize."""

    TOOL_PREFIX = None

    @vf.tool
    async def submit(self, verdict: str, root_cause_model: str = "", root_cause_columns: list[str] | None = None) -> str:
        """Record your verdict. verdict is "fault" or "no_fault". For "fault", root_cause_model is the model
        whose SQL you fixed and root_cause_columns are the columns of that model that were wrong. For
        "no_fault", give neither. You may call it again; the last call counts."""
        st = self.state
        st.submit_calls += 1
        sub, message = check_submit(verdict, root_cause_model, root_cause_columns, st.model_names)
        if sub is not None:
            st.submission = sub
        return message


if __name__ == "__main__":
    SubmitToolset.run()
