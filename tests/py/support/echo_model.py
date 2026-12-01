"""A third-party style ModelPort adapter, loaded only by name from config (provider swap test)."""

from agent.execution.application.ports import ModelReply, ModelRequest


class EchoModel:
    def __init__(self, greeting: str = "hi") -> None:
        self.greeting = greeting

    def complete(self, request: ModelRequest) -> ModelReply:
        return ModelReply(f"{self.greeting} {request.role}", (), [{"type": "text", "text": self.greeting}], 1, 1)
