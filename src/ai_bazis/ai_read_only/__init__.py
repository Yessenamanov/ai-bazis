"""Internal, stateless read-only assistant; caller supplies catalog and client."""
from .contracts import (AnswerResult, EvidenceSpan, MappingResult, Message, ModelClient,
                        ModelProposal, ModelRequest, ParameterEvidence, ToolResult, TurnTrace)
from .orchestrator import ReadOnlyAssistant
from .contracts import Act, ConversationResponsePlan, Move, Part
from .continuation import PilotContext

__all__ = ["ReadOnlyAssistant", "AnswerResult", "EvidenceSpan", "MappingResult", "Message",
           "ModelClient", "ModelProposal", "ModelRequest", "ParameterEvidence", "ToolResult", "TurnTrace",
           "Act", "ConversationResponsePlan", "Move", "Part", "PilotContext"]
