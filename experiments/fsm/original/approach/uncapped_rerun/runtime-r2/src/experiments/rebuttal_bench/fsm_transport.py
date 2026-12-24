"""Preserve known output-budget truncations without retrying an inference POST."""
from .transport import AuditedClient, save


class BudgetAwareClient(AuditedClient):
    def _request(self, route, method="GET", body=None):
        response = super()._request(route, method, body)
        if method == "POST" and route.endswith("/responses"):
            self.last_response = response
            self.last_conversation = body["conversation"]
        return response

    def generate(self, system, prompt, *, conversation_id=None):
        self.last_response = None
        try:
            response = super().generate(system, prompt, conversation_id=conversation_id)
        except RuntimeError:
            raw = self.last_response
            if (not raw or raw.get("status") != "incomplete" or
                    (raw.get("incomplete_details") or {}).get("reason") != "max_output_tokens"):
                raise
            partial = "\n".join(
                content["text"] for message in raw.get("output", []) if message.get("type") == "message"
                for content in message.get("content", []) if content.get("type") == "output_text")
            response = {
                "status": "incomplete", "incomplete_details": raw["incomplete_details"],
                "text": partial, "usage": raw["usage"], "response_id": raw["id"],
                "conversation_id": self.last_conversation, "model": self.model,
            }
            save(self.folder / "output-budget.json", response)
            return response
        return {**response, "status": "completed"}
