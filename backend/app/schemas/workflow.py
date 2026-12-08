from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class StepType(StrEnum):
    TRIGGER = "trigger"
    CLASSIFY = "classify"
    RETRIEVE = "retrieve"
    EXTRACT = "extract"
    AGENT = "agent"
    CONDITION = "condition"
    APPROVAL = "approval"
    ACTION = "action"
    WAIT = "wait"

class NodePosition(BaseModel):
    x: float = 0.0
    y: float = 0.0

class NodeDefinition(BaseModel):
    id: str
    type: StepType
    label: str
    config: dict[str, Any] = Field(default_factory=dict)
    position: NodePosition | None = None

class EdgeDefinition(BaseModel):
    id: str
    source: str
    target: str
    source_handle: str | None = None                                                 
    label: str | None = None

class WorkflowDAG(BaseModel):
    nodes: list[NodeDefinition] = Field(default_factory=list)
    edges: list[EdgeDefinition] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_graph(self) -> WorkflowDAG:
        if not self.nodes:
            return self

        node_ids = {n.id for n in self.nodes}
        if len(node_ids) != len(self.nodes):
            raise ValueError("Duplicate node IDs found in workflow DAG")

        for edge in self.edges:
            if edge.source not in node_ids:
                raise ValueError(f"Edge {edge.id} refers to non-existent source node: {edge.source}")
            if edge.target not in node_ids:
                raise ValueError(f"Edge {edge.id} refers to non-existent target node: {edge.target}")

        return self

class DAGValidationResult(BaseModel):
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    execution_order: list[str] = Field(default_factory=list)
