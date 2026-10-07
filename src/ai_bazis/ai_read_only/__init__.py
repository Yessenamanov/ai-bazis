"""Internal, stateless read-only assistant; caller supplies catalog and client."""
from .contracts import (AnswerResult, EvidenceSpan, MappingResult, Message, ModelClient,
                        ModelProposal, ModelRequest, ParameterEvidence, ToolResult, TurnTrace)
from .orchestrator import ReadOnlyAssistant

__all__ = ["ReadOnlyAssistant", "AnswerResult", "EvidenceSpan", "MappingResult", "Message",
           "ModelClient", "ModelProposal", "ModelRequest", "ParameterEvidence", "ToolResult", "TurnTrace"]
